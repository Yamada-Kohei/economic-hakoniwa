"""参入と撤退の段（フェーズ2-2）: 民営工場と民間銀行の参入、民営工場の撤退、差し押さえた施設の売却。
命令: 工業団地とオフィス街の指定（set_zone）、国有化と民営化、補助金。

民営工場の参入（市場経済と混合経済の島。計画経済の島では建たない）:
- 建てられるのは、民間が建てられる施設（facilities.yaml の private が false でなく、行政・銀行・運送
  業・町でない）のうち、経済体制で国営と決まっていない施設（混合経済の基幹産業は建たない）。
- 見込みの年の利益率 R（式 entry_return）に売れる見込みの割合を掛けた値が「借りる金利 +
  firms.entry_margin」を上回り、その財が直近 firms.price_turns ターンのうち firms.shortage_turns
  ターン以上品切れ（買いたい量に売りに出た量が、新しい工場の全力の産出の firms.entry_gap 倍以上足り
  ない）か、値段が原価の firms.cost_ratio 倍を超えているとき。売れる見込みの割合は、値段が合図なら直
  近の買いたい量の平均 ÷（今ある施設と新しい工場の全力の産出の合計）、品切れが合図なら直近の足りない
  量の平均 ÷ 新しい工場の全力の産出（どちらも1まで。両方なら大きい方）。1つの島で1ターンに
  firms.entries_per_turn 件まで、見込みの大きい順。原料（投入財）のどれかが島で作られていないか、工
  事の資材のどれかが島で作られておらず直近 firms.price_turns ターンに売りに出てもいない（国の倉庫の
  物は政府が売りに出さなければ買えない）か、原料が品切れ続き（数え方は産出の品切れと同じで、量は新し
  い工場の使う量で見る）の作り方では建たない。原料に新しい工場の使う量の firms.entry_gap 倍の空き
  （今ある施設の全力の産出 − 今ある施設の全力の使う量か直近の買いたい量の平均の大きい方）がなく、そ
  の原料を作る施設も島にこれ以上建てられない（鉱山の数の上限など）ときも建たない。
- 同じ財を作る民営工場が建設中か、動き出して firms.price_turns ターンたっていなければ、その財では参
  入しない（新しい工場が売り出した後の値段と品切れを見てから決める）。小売りを売る店（FM-69）と
  回収業者（FM-88）は待たず、工事中と開いて間もない分を合図から引いて見る（_shop_fill・_yard_fill）。
- 場所: 地形の合う空いた工業団地のマスのうち、通勤圏の失業者が要る人数の半分以上いて、見込みの利益率
  が最も高いマス（FM-100。firms.site_by_return が切なら、運賃の率が最も低いマス）。
- 資金: 建設費（今の資材の値段と平均賃金。設備投資補助を引く）の1割増しと、動き出すときの支払い（全
  力で firms.operating_turns ターン分。labor.pay_finishing_crew が入なら firms.opening_turns ターン
  分。FM-98）の firms.equity_share を資産を持つ層の預金から出資し、残りを
  銀行の建設資金で借りる（元金は工事が済んでから loans.grace_turns ターン据え置き、その後
  loans.construction_turns ターンで返す）。金利の低い銀行から順に、自己資本比率の規制と大口融資の規
  制（1つの借り手への残高は自己資本 × banking.large_exposure まで）の残りの分ずつ借り、借りきれない
  分は資産を持つ層が多く出資する。資産を持つ層の預金が足りないか、審査に通らなければ建たない。工事の
  資材と賃金は施設が自分の預金から払う。実績のない会社（資本家階級が新しく起こす会社と、できて
  firms.track_record_turns ターンたたない会社）は、借りるのを建設費の
  (1 − firms.startup_equity_share) までにする（創業融資）。資本家階級の預金で新しい会社の出資に
  足りなければ、持っている会社の株を担保に firms.pledge_ratio の分まで借りて足す（2026-11-03。
  economy/companies.py choose_investor）。
- 居抜きの売り（FM-60。2026-11-10）: 新しく建てる前に、差し押さえた施設と閉鎖に入った施設を、
  資本家階級（元の企業を除く）が「年の利益 ÷（売り値 ＋ 直す代金 ＋ 在庫）」で値踏みして買う
  （_sell_on_sale）。新しく建てる参入と合わせて firms.entries_per_turn 件まで。

撤退: 民営の独立採算の施設は、動かない（稼働率0で、売る在庫もない）まま firms.exit_idle_turns
ターン続くか、変動費の利益が firms.exit_loss_turns ターン続けてマイナス（全力の売上の
firms.exit_loss_margin を超える損）なら閉鎖に入る（economy["closing"]）。人を雇わず仕入れず、
在庫を売りながら居抜きで売りに出す。売れないまま firms.sale_turns ターンたったら、借入を預金で返し、
残りを出資者に返してマスを空ける（工業団地の指定は残る）。返しきれなければ倒産（動かさない差し押さえ）
にする。民営の工事が資材を買えずに firms.abandon_turns ターン進まなければ、工事をやめる（建設資金は
預金で返し、返しきれない分は貸し倒れ、買ってあった資材は国の倉庫へ）。

差し押さえた施設（FM-59）は、管財人の銀行が動かしながら売り値を firms.sale_cut_turns ごとに下げて
売りに出し、売れないまま撤退の決まり（動かない・赤字が続く・設備が傷みきる）に当たったら取り壊す（在庫
は国の倉庫へ、お金は管財人の運転資金を先に返してから請求の順に分ける）。

商社（フェーズ3-1）: 民営の商社が入れる島（計画経済でない島）では、島の商社の扱った重さが直近
trade.entry_turns ターンの平均で上限の trade.entry_threshold を超え、空いたオフィス街のマスがあり、
資産を持つ層が出資できれば、商社を1つ開く（hakoniwa_core/trade/setup.py の entry）。商社の撤退
（在庫・外貨・運ぶ途中の荷の始末が要る）は 3-1 では入れていない。

作り方の見直し（フェーズ3-2）: 作り方が複数ある民営の施設は、firms.recipe_turns ターンごとに変動費
の利益が一番大きい作り方を選び、今より firms.recipe_margin の割合以上大きければ替える
（_review_recipes）。鉱山の掘る物（鉱業資源の違う作り方）は替えない（facilities.switch_problem）。

民間銀行の参入: 参入の政策（policy.bank_entry。決めていなければ経済体制の既定）が「自由」なら、参入
した後の銀行1つあたりの島の預金 D が banking.entry_deposits を超え、預金 D を集めたときの利益の見込
み（今ある銀行の「賃金を払う前の利益 ÷ 預金」× D − 職員の賃金）の年率が、資本金に対して「政策金利 +
banking.entry_roe_margin」を超え、政策金利が今の銀行の預金金利より高く（開業した銀行が預金金利を上げ
て預金を集められる）、銀行の数が banking.max_banks 未満で、空いたオフィス街のマスがあれ
ば、島の預金の banking.entry_capital を資産を持つ層が出資して開業する。「許可制」なら免許の命令
（grant_bank_license）を出したときだけ開業する。開業した銀行は、預金が D に届くまで預金金利を政策金
利まで上げて預金を集める（銀行の段）。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from typing import Any, NamedTuple

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra, ledger, stock, stops, trade
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.kinds import AUTOMATES, ELECTRONICS, is_recycled, is_variant
from hakoniwa_core.economy import (
    OWNERS,
    SEIZED,
    STATE_FACILITIES,
    SUBSIDIES,
    Payer,
    arrears,
    banks,
    books,
    companies,
    default_accounting,
    dismissal,
    engineer_pay,
    equipment,
    facility_entity,
    funds,
    household,
    in_receivership,
    is_bank,
    is_on_sale,
    is_private_site,
    is_public_service,
    is_self_supporting,
    is_shut,
    is_stopped,
    is_transport,
    owner_entity,
    power_fuel,
    producer_services,
    productivity,
    receivership,
    recycling,
    retail,
    services,
    shares,
    standing,
    stocks,
)
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy.households import draw_founders, founders_room, owners_spare
from hakoniwa_core.economy.prices import (
    construction_cost,
    expected_price,
    hookup_cost,
    plan_own_materials,
    site_cost,
    site_material_cost,
    unit_cost,
    variable_profit,
)
from hakoniwa_core.economy.start import (
    fund_facility,
    init_facility,
    invest,
    next_payments,
    opening_turns,
    operating_capital,
    operating_cost,
)
from hakoniwa_core.geo import within
from hakoniwa_core.i18n import gettext
from hakoniwa_core.modules import stocks as stock_market
from hakoniwa_core.modules.banking import entry_policy, is_planned, settle_pledge_later
from hakoniwa_core.modules.failures import bankrupt, cancel_equity, close_foreclosure
from hakoniwa_core.modules.infrastructure import contracts
from hakoniwa_core.modules.market import ELECTRONICS_LEFT, GROUP_MERCHANT, MISSED, free_price
from hakoniwa_core.modules.production import (
    hookup_lengths,
    hookup_line,
    powered_tiles,
    unplugged_users,
)
from hakoniwa_core.naming import assign_serial
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    OWNER_STATE,
    ZONE_COMMERCIAL,
    ZONE_INDUSTRIAL,
    ZONE_NONE,
    ZONE_OFFICE,
    Facility,
    IslandState,
    LogEntry,
)
from hakoniwa_core.trade import merchant, offtake, send_to_market
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.trade import reentry as trade_reentry
from hakoniwa_core.trade import setup as trade_setup
from hakoniwa_core.trade import traders as trade_traders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, money_of, part, round_money, to_basis

# island.scratch: 参入の出資の足りない分を資本家階級が株を担保に借りる組み立て [(銀行, 額, 金利)]
# （_finance が作り、_build と _buy_foreclosed が借りる。2026-11-03）
ENTRY_PLEDGE = "entry_pledge"
# island.scratch: 共同出資（FM-77。firms.pool_equity）で、資本家階級が持つ会社から引き出して
# 新しい会社の出資に足す組み立て [(企業の番号, 額)]（_finance が作り、_build と _buy_foreclosed が
# 引き出す）
ENTRY_POOL = "entry_pool"
# economy.finance: 財 → 直近 firms.price_turns ターンの {わけ: 今ある施設の空いた力}（FM-91。
# firms.entry_spare が入のときだけ書く）。わけは、だれにでも当たる物（売れ行き・動き出す前）が ""、
# 原料と電力が足りない・高い物はその財の名前
SPARE = "spare"
# economy.finance: 財ごとの、海外の商人が売れ残した量（直近 firms.price_turns ターン。MK-61）
ABROAD = "abroad"
# economy.finance: 直近 firms.shortage_turns ターンに 1 度も売りに出なかった財の並び（MK-69。
# market.search_past_bids が入のときだけ書く。公定価格の財と、国が上限や下限を決めた財は入れない）。
# 値段の平均（average_prices）は、この財だけ今の値段
ABSENT = "absent"

NOT_PRIVATE = (
    "admin",
    "finance",
    "health",
    "housing",
    "monument",
    "security",
    "transport",
)  # 民間が建てない施設の分類


def private_allowed(defs: Defs, island: IslandState, kind: str) -> bool:
    """民間が建てられる・持てる施設か（regimes.yaml の private_entry。行政・銀行などは除く）。"""
    fdef = defs.facilities[kind]
    if fdef.get("private") is False or fdef.get("category") in NOT_PRIVATE:
        return False
    if fdef.get("buildable") is False or fdef.get("public_service"):
        return False
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    rule = regime.get("private_entry", "none")
    if rule == "non_core":
        return kind not in regime.get("state_owned", ())
    return rule == "any"


def _open_tile(tile: Any) -> bool:
    """指定のない人の住んでいないマス（空き地）か。"""
    return tile.zone == ZONE_NONE and tile.population == 0


def needs_site_work(
    island: IslandState, defs: Defs, config: GameConfig, kind: str, pos: tuple[int, int]
) -> bool:
    """民営の施設 kind を pos に建てるとき、造成（firms.site_work）が要るか（FM-61）: 工業団地に
    建てる工場（firms.open_land でない、用途の決まりのない施設。町の中の店でない）を、空いた
    施設のない空き地に建てるとき。"""
    if kind in config.get("firms.open_land") or defs.facilities[kind].get("zone"):
        return False
    if retail.is_shop(defs, kind) or island.facility_at(*pos) is not None:
        return False
    return _open_tile(island.tile(*pos))


def grid_hookup(
    island: IslandState,
    ctx: StageContext,
    kind: str,
    rname: str,
    pos: tuple[int, int],
    goods: set[str] | None = None,
) -> dict[str, Any] | tuple[str, dict[str, Any]] | None:
    """民営の工場 kind（作り方 rname）を pos に建てるときの引き込みの送電線（firms.grid_hookup。
    FM-84）: 電力を使う作り方で、pos が発電所のある送電網につながっていなければ、新しく引くマス
    tiles と、その資材 materials（送電網の 1 マス分の資材 × マスの数。1000 分の 1）と人手 labor
    （1 マス分の人手 × マスの数。人・ターン）。資材は、goods（島で作られているか売りに出ている財）に
    そろわなければ infrastructure.yaml の fallback（木の柱）。goods を渡さなければ定義の資材。

    切り替えが切か、電力を使わないか、もうつながっているか、店・建て増し（施設のマスを新しく
    取らない）なら None。陸づたいに届かないか島に発電所がなければ ("no_grid", {})、資材が
    そろわなければ ("materials", {"goods": [...]})（参入を止めるわけ）。"""
    defs, config = ctx.defs, ctx.config
    if not config.get("firms.grid_hookup"):
        return None
    power = config.get("power.good")
    if not defs.facilities[kind]["recipes"][rname].get("inputs", {}).get(power):
        return None
    if retail.is_shop(defs, kind) or fac.expansion_target(island, kind, *pos) is not None:
        return None
    tiles = hookup_line(island, defs, config, *pos)
    if tiles is None:
        return ("no_grid", {})
    if not tiles:
        return None
    work = _line_work(defs, len(tiles), goods)
    if isinstance(work, tuple):
        return work
    return {"tiles": [[x, y] for x, y in tiles], **work}


def _line_work(
    defs: Defs, n: int, goods: set[str] | None
) -> dict[str, Any] | tuple[str, dict[str, Any]]:
    """引き込みの資材と人手は、経路のうち新しく引くマスの数だけで決まる。"""
    line = infra.power_kind(defs)
    spec = defs.infrastructure[line]
    materials = spec["materials"]
    if goods is not None and set(materials) - goods:
        fallback = spec.get("fallback")
        if fallback is None or set(fallback) - goods:
            return ("materials", {"goods": sorted(set(materials) - goods)})
        materials = fallback
    return {
        "materials": {g: int(q) * n for g, q in sorted(materials.items())},
        "labor": round(spec.get("labor", 0) * n),
    }


def average_prices(island: IslandState, turns: int) -> dict[str, int]:
    """直近 turns ターンの値段の平均（記録がなければ今の値段）。続けて売りに出ていない財（ABSENT。
    MK-69）は、売り手がいた頃の値段を引きずらないように、今の値段。"""
    out = dict(island.economy.prices)
    absent = island.economy.finance.get(ABSENT, ())
    for good, history in island.economy.price_history.items():
        tail = history[-turns:]
        if tail and good not in absent:
            out[good] = max(1, sum(tail) // len(tail))
    return out


def entry_return(
    island: IslandState,
    ctx: StageContext,
    kind: str,
    recipe: str,
    prices: dict[str, int],
    freight: int,
    capital: int,
    pos: tuple[int, int] | None = None,
) -> float:
    """見込みの年の利益率 R = (12 × (変動費の利益 + 生産補助) − 設備の年の傷み) × (1 − 法人税率)
    ÷ 建設費（名前付きの式 entry_return の既定）。設備の年の傷みは、新品の設備が1年に傷む値打ち
    （回6。直す費用）。pos は建てるマス（生産性の係数に使う）。"""
    if capital <= 0:
        return 0.0
    probe = productivity.probe(island, ctx.defs, ctx.config, kind, recipe, pos)
    probe = producer_services.at_going_pay(island, ctx.config, probe, ctx.defs)
    prices = producer_services.entry_prices(island, ctx.defs, ctx.config, probe, prices, ctx.turn)
    wage = island.economy.average_wage
    profit = variable_profit(ctx.defs, ctx.config, probe, prices, wage, freight)
    outputs = ctx.defs.facilities[kind]["recipes"][recipe]["outputs"]
    sales = sum(prices.get(g, 0) * q // 1000 for g, q in outputs.items())
    subsidy = sum(
        part(sales, s["rate"])
        for s in island.policy.subsidies
        if s["kind"] == "production" and s.get("good") in outputs
    )
    tax = island.policy.corporate_tax / BASIS
    worn = equipment.yearly_wear(ctx.defs, ctx.config, kind, prices)
    return (YEAR * (profit + subsidy) - worn) * (1 - tax) / capital


def site_value(island: IslandState, ctx: StageContext, f: Facility, freight: int) -> float | None:
    """民営の工事 f の事業に払える建設費 V（W-292）: 参入の見込み entry_return が参入に要る利益率
    （EntryExit._threshold）にちょうど届く建設費。entry_return = 分子 ÷ 建設費 なので
    V = 分子 ÷ 要る利益率。分子（12 ×（変動費の利益 ＋ 生産補助）− 設備の年の傷み）×（1 − 法人税率）
    は参入と同じ式で、建てるマスの生産性と運賃、直近 firms.price_turns の平均の値段で出す
    （発注の前に出し、そのターンの指値の間は動かさない）。建て増しの工事は規模の分。銀行がなく
    参入できない島は None。"""
    threshold = EntryExit._threshold(island, ctx)
    if threshold == float("inf") or threshold <= 0:
        return None
    prices = average_prices(island, ctx.config.get("firms.price_turns"))
    numerator = entry_return(island, ctx, f.kind, f.recipe, prices, freight, 1, fac.position(f))
    return fac.scaled(f, numerator) / threshold


# 組で建てた原料の工場の印（FM-72）: {"kind": 使う工場, "recipe": 作り方, "until": 期限のターン,
# "partner": 続いて建った使う工場の番号}。使う工場が動き出すまで、原料の工場の撤退を数えない
GROUP_FOR = "group_for"


def pick_block(
    blocks: list[tuple[float, str, str, dict[str, Any]]],
) -> tuple[float, str, str, dict[str, Any]]:
    """参入しなかったわけのうち、見込みのいちばん大きい物。同じ見込みなら「原料が島で作られて
    いない」より、ほかのわけ（別の作り方で原料が足りない・採算が合わないなど）を先に出す。

    作り方を名前の順に見るので、建材工場の石材の作り方（石材が無い）と木材の作り方（木材が
    足りない）が同じ見込み 0 で並ぶと、前は石材の方だけが出て、木材の作り方を見ていないように
    読めた（ChatGPT の Steam 版 36 か月の試しの No.27）。"""
    return max(blocks, key=lambda b: (b[0], b[2] != "inputs_missing"))


# 組が期限までに揃わなかった島の記録（economy.finance）: {使う工場: 解いたターン}
GROUP_FAILED = "group_failed"


def group_cooling(island: IslandState, ctx: StageContext, kind: str) -> bool:
    """組（kind と原料の工場）が期限までに揃わずに解けて、firms.track_record_turns たっていないか
    （FM-72。建てては閉じるの繰り返しを避ける。現実でも、一度しくじった組み立ての計画に銀行と
    出資者はしばらく慎重になる）。"""
    failed = island.economy.finance.get(GROUP_FAILED, {})
    turn = failed.get(kind)
    return turn is not None and ctx.turn - turn < ctx.config.get("firms.track_record_turns")


def inner_cost(
    island: IslandState, ctx: StageContext, kind: str, rname: str, good: str, prices: dict[str, int]
) -> int:
    """原料の工場 kind が作り方 rname で作る good の、1単位あたりの変動費（原料・賃金・電気。設備の
    傷みは入れない）。組の中で使う原料はこの値段で数える（FM-72）。"""
    defs, config = ctx.defs, ctx.config
    probe = productivity.probe(island, defs, config, kind, rname, None)
    if engineer_pay.entry_enabled(island, defs, config, kind):
        probe = producer_services.at_going_pay(island, config, probe, defs)
    qty = fac.outputs_of(defs, probe).get(good, 0)
    if qty <= 0:
        return 0
    free = {**prices, **{g: 0 for g in defs.facilities[kind]["recipes"][rname]["outputs"]}}
    cost = -variable_profit(defs, config, probe, free, island.economy.average_wage, 0)
    return max(0, round(cost * QUANTITY_SCALE / qty))


def small_unit(config: GameConfig) -> int:
    """小さく建てる大きさの刻み（FM-85。全力の 1 つ分に対する 1000 分の 1）。"""
    unit = round(config.get("firms.small_entry")["unit"] * fac.FULL)
    return max(1, min(fac.FULL, unit))


def small_allowed(defs: Defs, kind: str) -> bool:
    """小さく建てられる施設の種類か（FM-85）。町の中の店（小売りの合図で別に建つ）・マスを持たない
    施設・記念碑・島に建てられる数の決まった施設（鉱山・油井など。小さく建てると数の枠を使う）は
    建てない。"""
    fdef = defs.facilities[kind]
    if retail.is_shop(defs, kind) or fdef.get("tileless") or fdef.get("monument"):
        return False
    return not fdef.get("max_per_island")


def round_up(milli: float, unit: int) -> int:
    """milli（1000 分の 1）を刻み unit の倍数に切り上げる（少なくとも unit）。"""
    whole = math.ceil(milli - 1e-9)
    return max(unit, -(-whole // unit) * unit)


def full_equivalent(amount: Any, portion: int) -> Any:
    """全力の portion / 1000 の大きさの施設の額 amount を、全力の 1 つ分に直す（FM-85。見込みの
    利益率は大きさによらないので、全力の 1 つ分の見込みと比べる）。portion が 1000 なら amount。"""
    return amount if portion == fac.FULL else amount * fac.FULL / portion


def small_part(
    defs: Defs,
    kind: str,
    recipe: Mapping[str, Any],
    shortages: dict[str, list[int]],
    demand: dict[str, list[int]],
    capacity: dict[str, int],
    unit: int,
) -> int | None:
    """小さく建てる大きさ（FM-85。全力の 1 つ分に対する 1000 分の 1）: 作り方 recipe の産出物を
    島で作る所がない（動いている施設の全力の産出がどれも 0）とき、財ごとの直近の買いたい量と
    足りない量の平均の大きいほう ÷ 全力の産出 の一番大きい値を、刻み unit に切り上げた大きさ。
    作る所がある・合図の量がない・全力の 1 つ分に届く・小さく建てられない施設なら None。"""
    if not small_allowed(defs, kind):
        return None
    best = 0.0
    for g, qty in recipe["outputs"].items():
        if capacity.get(g, 0) > 0:
            return None
        if qty <= 0:
            continue
        wanted = demand.get(g, [])
        short = shortages.get(g, [])
        level = max(
            sum(wanted) / len(wanted) if wanted else 0.0,
            sum(short) / len(short) if short else 0.0,
        )
        best = max(best, level / qty)
    if best <= 0:
        return None
    portion = round_up(best * fac.FULL, unit)
    return portion if portion < fac.FULL else None


def maker_part(defs: Defs, kind: str, need: float, portion: int, unit: int) -> int:
    """組（FM-72）の使う工場を全力の portion / 1000 で建てるとき（FM-85）の、原料の工場 kind 1 つの
    大きさ: 使う量（need × portion。原料の工場の全力の 1 つ分に対する 1000 分の 1）が 1 つ分に
    届かず小さく建てられる施設なら、刻みに切り上げた大きさ。届くか、小さく建てられなければ全力。"""
    total = need * portion
    if total >= fac.FULL or not small_allowed(defs, kind):
        return fac.FULL
    return min(fac.FULL, round_up(total, unit))


def small_growth(f: Facility, history: list[int], unit: int) -> tuple[int, float]:
    """小さく建てた施設 f（FM-85）を建て増す大きさ（全力の 1 つ分に対する 1000 分の 1）と、その
    売れる見込みの割合: 売り逃した量の平均（f の全力に対する 1000 分の 1。market の
    record_missed）を全力の 1 つ分に対する量に直し、刻み unit に切り上げた大きさ（1 つ分まで）。"""
    have = fac.part_of(f)
    missed = sum(history) / len(history) * have / fac.FULL
    portion = min(fac.FULL - have, round_up(missed, unit))
    return portion, min(1.0, missed / portion)


# 参入の候補と組（FM-72）の型（rank_entries）
EntryCandidate = tuple[float, str, str, int, float, int, int, int]
EntryGroup = tuple[float, str, str, dict[str, Any], float, int]


class GradeEstimate(NamedTuple):
    """段階工事の見込み。機械を使う分だけそろえる場合は全量でも part に 1000 を入れる。"""

    annual_return: float
    earnings: int
    capital: int
    part: int | None
    price_earnings: int | None


class Placed(NamedTuple):
    """民営の新しい施設を建てる場所（EntryExit._place）: マス、そこでの運賃の率、造成と引き込みの
    送電線を足した建設費、引き込みの送電線（いらなければ None）。"""

    pos: tuple[int, int]
    freight: int
    capital: int
    hookup: dict[str, Any] | None


def rank_entries(
    candidates: list[EntryCandidate], groups: Mapping[tuple[str, str, int], EntryGroup]
) -> list[EntryCandidate]:
    """参入の候補（見込み × 売れる見込みの割合, 施設, 作り方, 建設費, 売れる見込みの割合, 補助の率,
    先に払う補助, 建てる大きさ）を、見込みの高い順に並べる（FM-72・FM-85）。

    組（FM-72）の原料の工場の候補は、組の見込みと売れる見込みの割合に上げる（単体の見込みのほうが
    高ければそのまま）。組は (原料の工場, 作り方, 建てる大きさ) ごとで、上げるのはその大きさで建てる
    候補だけ。施設と作り方ごとに見込みの一番高い候補を 1 つ残す。

    大きさで分けないと、小さく建てる使う工場の組（原料の工場も小さい）の見込みが、ほかの組の全力の
    原料の工場の候補にも付き、小さい原料の工場で見た組の採算と融資の審査で全力の工場を建ててしまう
    （W-288 の Codex の見直し）。全力の参入だけ（切り替えが切）なら大きさはどれも全力で、組を
    (原料の工場, 作り方) ごとに持つのと同じ。

    ここで付けた見込みは並べるためだけの物。小さく建てる切り替えが入なら、場所では単体と組の採算を
    それぞれの売れる見込みの割合で出し直して良いほうを採る（EntryExit._try_enter。Codex の見直し
    #9432）。"""
    ranked = list(candidates)
    for (mkind, mname, mpart), group in groups.items():
        for i, c in enumerate(ranked):
            if (c[1], c[2], c[7]) == (mkind, mname, mpart) and c[0] < group[0]:
                ranked[i] = (group[0], *c[1:4], group[4], *c[5:])
    best = {(c[1], c[2]): c for c in sorted(ranked)}
    return sorted(best.values(), reverse=True)


def group_size(defs: Defs, recipe: dict[str, Any], good: str, mrecipe: dict[str, Any]) -> float:
    """使う工場 1 つが全力で使う原料 good を、原料の工場いくつ分で作るか（need。FM-72）。"""
    return recipe["inputs"][good] / mrecipe["outputs"][good]


def group_inner(
    island: IslandState,
    ctx: StageContext,
    kind: str,
    rname: str,
    makers: dict[str, tuple[str, str]],
    prices: dict[str, int],
    portion: int = fac.FULL,
) -> tuple[dict[str, int], float, float]:
    """組（FM-72）の見積もりのもと: 組の中の原料を原料の工場の変動費にした値段、原料の工場の
    建設費の和（要る数 need を整数に切り上げ）、原料の工場の設備の年の傷みの和。

    portion は使う工場を小さく建てるとき（FM-85）の大きさ。そのときの原料の工場は maker_part の
    大きさ（1 つ分に届けば全力を要る数だけ）で、建設費と傷みの和は使う工場の全力の 1 つ分に直した
    額（× 1000 / portion）。"""
    defs, config = ctx.defs, ctx.config
    recipe = defs.facilities[kind]["recipes"][rname]
    wage = island.economy.average_wage
    inner = dict(prices)
    capital: float = 0
    worn = 0.0
    unit = small_unit(config) if portion != fac.FULL else fac.FULL
    for good, (mkind, mname) in sorted(makers.items()):
        mrecipe = defs.facilities[mkind]["recipes"][mname]
        need = group_size(defs, recipe, good, mrecipe)
        if portion == fac.FULL:
            count: float = math.ceil(need - 1e-9)
        else:
            mpart = maker_part(defs, mkind, need, portion, unit)
            pieces = 1 if mpart < fac.FULL else math.ceil(need * portion / fac.FULL - 1e-9)
            count = pieces * mpart / portion
        capital += count * round_money(construction_cost(defs, mkind, prices, wage))
        worn += count * equipment.yearly_wear(defs, config, mkind, prices)
        inner[good] = inner_cost(island, ctx, mkind, mname, good, prices)
    return inner, capital, worn


def group_return(
    island: IslandState,
    ctx: StageContext,
    kind: str,
    rname: str,
    makers: dict[str, tuple[str, str]],
    prices: dict[str, int],
    freight: int,
    capital: float,
    pos: tuple[int, int] | None = None,
    portion: int = fac.FULL,
) -> float:
    """組の参入（FM-44 の組。FM-72）の見込みの年の利益率: 使う工場 kind と、島で作られていない
    原料を作る工場（makers）をひと組で見る。使う工場を小さく建てるとき（FM-85）は、portion に
    その大きさを渡し、capital は使う工場の全力の 1 つ分の額で渡す（group_inner）。

    - 建設費は使う工場の capital と、原料の工場の建設費 × 要る数（need を整数に切り上げ）の和。
    - 組の中の原料は、島の値段でなく原料の工場の変動費で数える（島の値段はだれも作っていないので
      初めの値段のまま、原価を割っていることが多い）。変動費は実際に使う量（need）だけ。
    - 設備の年の傷みも、原料の工場の数だけ足す。

    前は原料の工場を単体で、今の原料の値段で見たので、部品の値段が原価割れのままの島では部品
    工場が要る利益率に届かず、自動車工場も部品工場も建たなかった（W-26。HAL の 6 組で、民営の
    自動車工場は 500 ターンで 1 か所）。"""
    inner, extra, worn = group_inner(island, ctx, kind, rname, makers, prices, portion)
    total = capital + extra
    if total <= 0:
        return 0.0
    r = ctx.formula("entry_return")(island, ctx, kind, rname, inner, freight, total, pos)
    tax = island.policy.corporate_tax / BASIS
    return r - worn * (1 - tax) / total


def group_earnings(
    island: IslandState,
    ctx: StageContext,
    kind: str,
    rname: str,
    makers: dict[str, tuple[str, str]],
    prices: dict[str, int],
    freight: int,
    capital: int,
    portion: int = fac.FULL,
) -> int:
    """組（FM-72）の変動費の利益（1ターン）のうち、原料の工場の分（建設費の割合で分ける）。
    原料の工場の融資の審査に使う（銀行は組の事業として返せるかを見る。単体の部品工場は買い手が
    建つまで売れず、審査に通らない）。使う工場を小さく建てる組（FM-85）は、その大きさの分。"""
    inner, extra, _ = group_inner(island, ctx, kind, rname, makers, prices, portion)
    probe = productivity.probe(island, ctx.defs, ctx.config, kind, rname, None)
    if engineer_pay.entry_enabled(island, ctx.defs, ctx.config, kind):
        probe = producer_services.at_going_pay(island, ctx.config, probe, ctx.defs)
    profit = variable_profit(
        ctx.defs, ctx.config, probe, inner, island.economy.average_wage, freight
    )
    total = capital + extra
    if total <= 0:
        return 0
    if portion == fac.FULL:
        return round(profit * extra / total)
    return round(profit * extra / total * portion / fac.FULL)


class EntrySupply:
    """市場が 1 島の値段を記録する間、値段の変更に左右されない参入の条件。"""

    def __init__(self, island: IslandState, ctx: StageContext):
        self.threshold = EntryExit._threshold(island, ctx)
        if self.threshold == float("inf"):
            return  # 銀行がなければ原料や設備を調べない
        self.supplied = EntryExit._supplied(island, ctx)
        self.capacity = EntryExit._capacity(island, ctx)
        self.busy = EntryExit._pipeline(island, ctx)


def entry_price(
    island: IslandState, ctx: StageContext, good: str, supply: EntrySupply | None = None
) -> int | None:
    """島に新しく建つ民営の施設が、財 good を作って参入に要る利益率（_threshold）に届く一番安い
    値段（W-186 回2。market の _record が、売りに出ない財の値段を上げる先に使う）。

    参入の候補（_try_enter と同じ: 民営で建てられ、資源と気候が合い、原料が島で手に入る作り方）
    ごとに、建てる場所（_site。空き地なら造成の費用を足した建設費。FM-61）の生産性と運賃で、
    ほかの値段は今のまま good の値段だけを動かした
    ときの見込みの利益率（式 entry_return。値段に1次）に売れると見込む割合（_fill）を掛けて、
    要る利益率に届く値段を2点から解く。候補がない・
    建てる場所がない・銀行がない（参入できない）なら None。作れず輸入もない財は上がらない（前は
    島で最後の農場が閉じると、買いたい人がいても穀物の値段が動かず、新しい農場の見込みが赤字の
    まま建たなかった）。"""
    defs, config = ctx.defs, ctx.config
    if supply is None:
        supply = EntrySupply(island, ctx)
    threshold = supply.threshold
    if threshold == float("inf"):
        return None
    # 履歴のない財は、直前に探り直した値段がほかの財の原価にも入る。
    prices = average_prices(island, config.get("firms.price_turns"))
    wage = island.economy.average_wage
    supplied, capacity, busy = supply.supplied, supply.capacity, supply.busy
    estimate = ctx.formula("entry_return")
    settings = config.get("firms")
    shortages = island.economy.finance.get("shortages", {})
    demand = island.economy.finance.get("demand", {})
    small_on = settings["small_entry"]["enabled"]  # 小さく建てる（FM-85）
    history = island.economy.finance.get("supply", {})
    on_sale = {g for g, h in history.items() if any(h)} if small_on else set()  # 4 版
    best = None
    for kind in defs.makers_of(good):
        if not private_allowed(defs, island, kind):
            continue
        fdef = defs.facilities[kind]
        capital = round_money(construction_cost(defs, kind, prices, wage))
        for rname, recipe in sorted(fdef["recipes"].items()):
            if is_variant(rname, recipe) or not recipe["outputs"].get(good):
                continue
            missing = sorted(
                set(recipe.get("inputs", {})) - set(recipe.get("optional_inputs", ())) - supplied
            )
            makers = None
            if missing:
                # 原料が島で作られていなくても、島の原料で原料の工場を建てられるなら、組で見る
                # （FM-72）
                if group_cooling(island, ctx, kind):
                    continue
                makers = EntryExit._makers(island, ctx, missing, supplied, busy)
                if makers is None:
                    continue
            if fac.recipe_problem(defs, island, kind, rname) is not None:
                continue
            if not recycling.entry_room(island, defs, config, kind, rname):
                continue  # 回収業者と電炉などは続けて集まるくずが足りるときだけ（FM-88）
            portion = fac.FULL
            if small_on:
                # 小さく建てる（FM-85）: _try_enter と同じ大きさと、その大きさの売れる見込みの割合
                pay = producer_services.entry_pay(island, defs, config, kind)
                cost = unit_cost(defs, config, kind, recipe, prices, wage, engineer_wage=pay)
                fill = EntryExit._plant_fill(
                    island, ctx, kind, recipe, shortages, demand, capacity, prices, cost
                )
                fill, portion = EntryExit._small_fill(
                    defs,
                    config,
                    kind,
                    recipe,
                    fill,
                    shortages,
                    demand,
                    capacity,
                    prices,
                    cost,
                    on_sale,
                    (island, ctx) if fdef.get("urban_mine") else None,
                )
                if fill <= 0:
                    continue
            site = EntryExit()._site(island, ctx, kind, rname, portion)  # 建てる場所の生産性と運賃
            if isinstance(site, str):
                continue  # 建てる場所がない
            pos, freight = site
            built = capital  # 小さく建てるときも、全力の 1 つ分に直した建設費（造成も同じ割合）
            if needs_site_work(island, defs, config, kind, pos):  # 空き地の造成（FM-61）
                built += round_money(site_cost(defs, config, kind, prices, wage))
            hookup = grid_hookup(island, ctx, kind, rname, pos)  # 引き込みの送電線（FM-84）
            if isinstance(hookup, tuple):
                continue  # 発電所のある送電網へつなげない
            if hookup is not None:
                # 線は小さく建てる工場（FM-85）も全部の長さ。built は全力の 1 つ分に直した額
                # なので、線の費用も × 1000 / portion に直して足す（_try_enter の full_equivalent
                # と同じ見方）
                line_cost = round_money(hookup_cost(hookup, prices, wage))
                built += round_money(full_equivalent(line_cost, portion))
            if not small_on:
                # 新しい施設が売れると見込む割合（_fill。品切れの量 ÷ 全力の産出）だけ見込みが減る
                pay = producer_services.entry_pay(island, defs, config, kind)
                cost = unit_cost(defs, config, kind, recipe, prices, wage, engineer_wage=pay)
                fill = EntryExit._plant_fill(
                    island, ctx, kind, recipe, shortages, demand, capacity, prices, cost
                )
                if fill <= 0:
                    continue
            low = max(1, prices.get(good, 1))
            if makers is None:
                r1, r2 = (
                    estimate(island, ctx, kind, rname, {**prices, good: p}, freight, built, pos)
                    for p in (low, 2 * low)
                )
            else:
                r1, r2 = (
                    group_return(
                        island,
                        ctx,
                        kind,
                        rname,
                        makers,
                        {**prices, good: p},
                        freight,
                        built,
                        pos,
                        portion,
                    )
                    for p in (low, 2 * low)
                )
            if r2 <= r1:
                continue
            price = max(1, round_money(low + (threshold / fill - r1) * low / (r2 - r1)))
            best = price if best is None else min(best, price)
    return best


def capital_subsidy(island: IslandState, kind: str, recipe: dict[str, Any]) -> int:
    """設備投資補助の率（1万分の1。品目の合計）。"""
    return sum(
        s["rate"]
        for s in island.policy.subsidies
        if s["kind"] == "capital" and s.get("good") in recipe["outputs"]
    )


class EntryExit(IslandStage):
    name = "entry_exit"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        if not island.has_economy:
            return
        # 銀行の段で払いきれなかった株担保の借入の返済を、配当の入った後・出資の前に払う（W-238）
        settle_pledge_later(island, ctx)
        self._record_shortages(island, ctx)
        self._review_recipes(island, ctx)
        self._exits(island, ctx)
        self._foreclosures(island, ctx)
        if not is_planned(ctx.defs, island):
            # 国営の海運業の政府引き取り（W-308 の 0。民営の売りの輪とは別の道）
            self._take_over_shipping(island, ctx)
            # 居抜きの売り（FM-60）を先に。新しく建てる参入と合わせて firms.entries_per_turn 件まで
            if producer_services.enabled(ctx.config):
                # 企業向けサービスの事業所は、今ある会社の建て増しを新しい会社より先に見る（オフィス
                # 街のマスを増やさない。設計書 17 PS-05）
                self._invest(island, ctx, offices=True)
            slots = ctx.config.get("firms.entries_per_turn")
            slots -= self._sell_on_sale(island, ctx, slots)
            for _ in range(slots):
                if not self._enter(island, ctx, shops=False):
                    break
            if ctx.config.get("firms.entries_per_turn") > 0:
                self._enter(island, ctx, shops=True)  # 店は工場と別に1島1ターン1店まで（FM-69）
            self._invest(island, ctx)
            self._raise_grades(island, ctx)
        self._bank_entry(island, ctx)
        stock_market.exchange_entry(island, ctx)  # 民間の証券取引所（設計書 16。切なら何もしない）
        trade_setup.entry(island, ctx.defs, ctx.config, is_planned(ctx.defs, island), ctx.turn)
        trade_setup.cover_sites(island, ctx)  # 建て増しの工事の払いを元の商社が補う（W-308）
        trade_setup.expand(  # 商社の建て増し（W-308）
            island,
            ctx,
            is_planned(ctx.defs, island),
            lambda f, amount, earnings: self._trader_loans(island, ctx, f, amount, earnings),
            lambda f: self._works_supplied(island, ctx, f),
        )
        # 海運の後継の会社（W-308。切り替えが切なら何もしない）
        trade_reentry.place_successor(island, ctx)
        # 土木業者の参入（W-270。埋まらなかった工事が続けば、資産を持つ層が出資して開く。IN-35）
        contracts.settle_new(island, ctx.config)
        contracts.entry(island, ctx.defs, ctx.config, is_planned(ctx.defs, island))
        private = [
            f
            for f in island.facilities
            if f.owner == OWNER_PRIVATE and not is_bank(ctx.config, f) and fac.located(f)
        ]
        island.stats["firms.private"] = sum(1 for f in private if f.built)
        island.stats["firms.private_sites"] = sum(1 for f in private if not f.built)

    # --- 品切れの記録 -------------------------------------------------------------------

    @staticmethod
    def _record_shortages(island: IslandState, ctx: StageContext) -> None:
        """財ごとの、買いたい量に売りに出た量が足りなかった量と、買いたい量と、売りに出た量と、
        売れた量（直近 firms.price_turns ターン）。買いたい量には、発電所が燃料の備えの買いで補充
        する分も足す（FM-97。power.fuel_reserve_in_demand が切なら足さない）。"""
        keep = ctx.config.get("firms.price_turns")
        finance = island.economy.finance
        for key, amount in (
            ("shortages", lambda m: max(0, power_fuel.burned(island, m) - m.supply)),
            ("demand", lambda m: power_fuel.burned(island, m)),
            ("supply", lambda m: m.supply),
            ("sold", lambda m: m.volume),  # 売れた量（見込みの値段 prices.expected_price）
        ):
            history = finance.setdefault(key, {})
            seen = set()
            for m in island.markets:
                history[m.good] = [*history.get(m.good, []), amount(m)][-keep:]
                seen.add(m.good)
            for good in list(history):
                if good not in seen:
                    history[good] = [*history[good], 0][-keep:]
        finance.pop(ABSENT, None)
        if ctx.config.get("market.search_past_bids"):  # 続けて売りに出ていない財（MK-69）
            short = ctx.config.get("firms.shortage_turns")
            offers = finance["supply"]
            finance[ABSENT] = sorted(
                g
                for g, h in offers.items()
                if len(h) >= short and not any(h[-short:]) and free_price(island, ctx, g)
            )
        if ctx.config.get("firms.recipe_steady_inputs"):  # 海外の商人が売れ残した量（MK-61）
            abroad = {m.good: m.sellers.get(GROUP_MERCHANT, (0, 0)) for m in island.markets}
            history = finance.setdefault(ABROAD, {})
            for good in sorted(set(history) | set(abroad)):
                offered, sold = abroad.get(good, (0, 0))[:2]
                history[good] = [*history.get(good, []), max(0, offered - sold)][-keep:]
        # 商社の引き取り契約を島の作り手が引き受けられなかった量（W-307）は、買いたい量と品切れに
        # 重み 1 で足す（参入の合図。市場に出ない輸出向けの需要）
        for good, qty in island.scratch.get(offtake.UNMET, {}).items():
            for key in ("shortages", "demand"):
                history = finance.setdefault(key, {}).setdefault(good, [0])
                history[-1] += qty
        if ctx.config.get("firms.entry_spare"):
            if is_planned(ctx.defs, island):  # 民営の参入がない。体制が戻ったとき古い記録を見ない
                finance.pop(SPARE, None)
            else:
                EntryExit._record_spare(island, ctx, keep)  # FM-91

    @staticmethod
    def _record_spare(island: IslandState, ctx: StageContext, keep: int) -> None:
        """財ごとの、今ある施設（国営も。工事中・閉鎖中・差し押さえ中を除く）が、新しく建つ施設にも
        同じく当たるわけで使い残した力（FM-91）を、わけごとに直近 keep ターン残す。

        使い残した力は、作り方の産出 × (設備の傷みで動ける割合 − 稼働率)。わけは施設の止まったわけ
        （stops）で分ける: 売れ行きに合わせて作る量を下げた（target）と、工事が済んでまだ動いて
        いない（starting）は、だれにでも当たるので ""。原料が品切れ（input）か高くて採算が合わない
        （input_price）は、その原料の名前（電力も）。電力不足（power）は電力の名前。資金・賃金・人手・
        技術者・設備の傷み・送電網につながっていない・災害など、その施設やその場所だけのわけは数えない
        （新しい施設は新しい資金と設備で、人のいる場所に建つ）。"""
        spare = EntryExit._resting(island, ctx)
        history = island.economy.finance.setdefault(SPARE, {})
        for good in sorted(set(history) | set(spare)):
            history[good] = [*history.get(good, []), spare.get(good, {})][-keep:]

    @staticmethod
    def _resting(island: IslandState, ctx: StageContext) -> dict[str, dict[str, int]]:
        """財ごとの、今ある施設が使い残した力（わけ → 量。_record_spare の説明のとおり）。"""
        defs = ctx.defs
        power = ctx.config.get("power.good")
        spare: dict[str, dict[str, int]] = {}
        for f in island.facilities:
            if not f.built or is_stopped(f):
                continue
            head, tail = stops.split(f.status)
            if head in (stops.TARGET, stops.STARTING):
                key = ""
            elif head in (stops.INPUT, stops.INPUT_PRICE) and tail:
                key = tail
            elif head == stops.POWER:
                key = power
            else:
                continue
            room = fac.equipment_cap(f) - f.operating_rate
            if room <= 0:
                continue
            for good, qty in fac.recipe_of(defs, f).get("outputs", {}).items():
                amount = fac.scale(qty, room)
                if amount > 0:
                    row = spare.setdefault(good, {})
                    row[key] = row.get(key, 0) + amount
        return spare

    @staticmethod
    def _spare_for(recipe: dict[str, Any], rows: list[dict[str, int]]) -> list[int]:
        """記録したターンごとの、作り方 recipe の新しい施設にも当たる使い残しの力（FM-91）:
        だれにでも当たるわけ（""）と、作り方の原料（なくても動く消耗品は除く）のわけの和。"""
        optional = set(recipe.get("optional_inputs", ()))
        keys = {""} | {g for g in recipe.get("inputs", {}) if g not in optional}
        return [sum(q for k, q in row.items() if k in keys) for row in rows]

    @staticmethod
    def _spare(island: IslandState, ctx: StageContext) -> dict[str, list[dict[str, int]]] | None:
        """参入と居抜きの買いで見る使い残しの力の記録（FM-91）。firms.entry_spare が切なら None
        （前のまま見ない）。参入が見合う値段（entry_price）は、作り手がいても原料で止まって売りに
        出ない財の値段を上げる先なので見ない。"""
        if not ctx.config.get("firms.entry_spare"):
            return None
        return island.economy.finance.get(SPARE, {})

    # --- 撤退 -------------------------------------------------------------------------

    # --- 作り方の見直し（フェーズ3-2） ---------------------------------------------------

    def _review_recipes(self, island: IslandState, ctx: StageContext) -> None:
        """民営の施設は firms.recipe_turns ターンごとに、変動費の利益（直近の値段の平均で、全力
        で動いたとき）が一番大きい作り方を選び、今の作り方より firms.recipe_margin の割合以上
        大きければ替える（次の市場の段で替える。facilities.RECIPE_NEXT）。

        島で品切れの財（_missing。直近 firms.price_turns ターン1つも売りに出ず、買いたい人のいた
        財）を作れる作り方のある施設は、順番を待たずに毎ターン見直す（回4。穀物が島から消えても、
        綿に替えた農場が1年後の見直しまで穀物に戻らず、そのあいだに町が飢えた）。"""
        for f, choice in self._recipe_choices(island, ctx, OWNER_PRIVATE):
            f.ext[fac.RECIPE_NEXT] = choice

    @classmethod
    def _recipe_choices(
        cls, island: IslandState, ctx: StageContext, owner: str, crops_only: bool = False
    ) -> Iterator[tuple[Facility, str]]:
        """持ち主 owner の施設のうち、この見直しの順番の施設が替える作り方（施設, 作り方）を順に
        出す。呼び手が RECIPE_NEXT を書いてから次の施設を見るので、同じターンに前の施設が替えると
        決めた作物は、次の施設の見直しで替えたばかりの作物に数える（_switched_into）。
        crops_only なら畑の作物（育つ期間のある作り方）だけを見る（国営の農場。
        state_crop_choices）。"""
        defs, config = ctx.defs, ctx.config
        settings = config.get("firms")
        margin = to_basis(settings["recipe_margin"])
        prices: dict[str, int] | None = None
        imports: dict[str, int] = {}
        supplied: set[str] = set()
        rates: dict[int, int] = {}
        missing = _missing(island.economy.finance)
        for f in sorted(island.facilities, key=lambda f: f.id):
            recipes = defs.facilities[f.kind]["recipes"]
            urgent = any(g in missing for r in recipes.values() for g in r["outputs"])
            if (
                len(recipes) < 2
                or f.owner != owner
                or not f.built
                or not fac.on_map(f)
                or is_stopped(f)  # 管財人が動かしている施設は見直す（FM-59）
                or fac.RECIPE_NEXT in f.ext
                # 受けた注文の船を造り終えるまでは替えない（FX-117。造船所が途中で軍艦に替わると、
                # 注文は 1 隻も進まずに期日を過ぎる）
                or (ship_orders.priced(config) and ship_orders.backlog(f) > 0)
                or (crops_only and not fac.grow_turns(defs, f.kind, f.recipe))
                or ((ctx.turn + f.id) % settings["recipe_turns"] and not urgent)
            ):
                continue
            if prices is None:
                prices = average_prices(island, settings["price_turns"])
                imports = cls._import_prices(island, ctx)
                supplied = cls._supplied(island, ctx)
                rates = freight_rates.facility_rates(island, defs, config)
            busy = cls._switched_into(island, ctx)
            profits = cls._recipe_profits(
                island, ctx, f, prices, supplied, rates.get(f.id, 0), busy, missing, imports
            )
            if crops_only:
                profits = {n: v for n, v in profits.items() if fac.grow_turns(defs, f.kind, n)}
            now = profits.get(f.recipe, 0)
            if not profits:
                continue
            choice = max(sorted(profits), key=lambda name: profits[name])
            if choice != f.recipe and profits[choice] - now > part(abs(now), margin):
                yield f, choice

    @staticmethod
    def _switched_into(island: IslandState, ctx: StageContext) -> set[str]:
        """作り方を替えて作り始めてから firms.price_turns ターンたたない財と、替えると決めて
        まだ替えていない作り方の財（命令と民営の見直しの両方）、畑を蒔き直している途中の作物、
        工事中か工事が終わって firms.price_turns ターンたたない施設の作る物。新しい民営工場の参入
        （_pipeline）と同じく、その施設が売り出した後の値段と売れ行きを見てから次を決める。"""
        defs = ctx.defs
        recent = ctx.turn - ctx.config.get("firms.price_turns")
        goods: set[str] = set()
        for f in island.facilities:
            if not f.built:
                # 工事中の施設（国の工事も）が作る物も、動き出した後の値段を見てから決める（回6。
                # 国が綿の農場を建てている間に民営の農場が綿に替え、両方が動き出して綿が余り、値段が
                # 初めの 1% まで落ちた）
                if not fac.is_housing(ctx.config, f):
                    goods |= set(fac.recipe_of(defs, f)["outputs"])
                continue
            pending = f.ext.get(fac.RECIPE_NEXT)
            if pending in defs.facilities[f.kind]["recipes"]:
                goods |= set(defs.facilities[f.kind]["recipes"][pending]["outputs"])
            never = -(10**9)
            if max(f.ext.get(fac.RECIPE_CHANGED, never), f.ext.get(fac.FINISHED, never)) > recent:
                goods |= set(fac.recipe_of(defs, f)["outputs"])
            if fac.FIELDS in f.economy or f.ext.get(fac.CROP_READY, -(10**9)) > recent:
                # 畑を蒔き直している途中か、蒔き直し終えたばかりの作物（回3）
                goods |= set(defs.facilities[f.kind]["recipes"][f.recipe]["outputs"])
        return goods

    @staticmethod
    def _recipe_profits(
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        prices: dict[str, int],
        supplied: set[str],
        rate: int,
        busy: set[str] | None = None,
        missing: set[str] | None = None,
        imports: dict[str, int] | None = None,
    ) -> dict[str, int]:
        """施設 f が選べる作り方ごとの変動費の利益（今の作り方を含む）。原料のうち海外の商人から
        しか買えない財は、商人の売り値で見る（imports。_import_prices）。選べるのは、島で使える
        作り方（鉱業資源と気候）のうち、原料がどれも島で手に入り、今より多く使う原料は直近に
        売りに出た量が買いたい量より増える分以上多く、産出物に買い手のいる（直近に買いたい量が
        あった）作り方（今と同じ原料を倍使う作り方に替えて、その原料が品切れになったため）。
        今作っていない産出物は、直近の買いたい量が売りに出た量を、新しい作り方の全力の産出の
        firms.entry_gap 倍以上上回っていなければ選ばない（綿の値段が高いターンに民営の農場が
        そろって綿に替え、綿が余って値段が初めの 0.1 倍まで下がった）。ほかの施設が作り方を
        替えて作り始めたばかりの財（busy。_switched_into）も選ばない（嗜好品の値段が高いうちに、
        民営の農場が1ターンずつずれて3つとも嗜好品に替え、島の穀物がなくなった。替えた農場の
        売り出しが直近の平均に効く前に、次の農場が替えていた）。島で品切れの財（missing）は、
        買いたい量によらず選べる（作る量は操業目標が買えなかった量に合わせるので余らない。回4。
        飢饉で村の人が畑に戻ると、市場で買いたい量が農場1つの産出の半分に届かず、穀物に戻らな
        かった）。

        回収業者（FM-88）は、続けて集められるくずで動ける割合（recycling.outlook）を利益に掛けて
        比べ、その割合が recycling.entry_share に届かない作り方へは替えない（銅くずのない島で
        銅くずの作り方に替えて止まらないように。ネオンの見直し #9589）。

        これから替える自動化の作り方は、automation.pays_ask が入なら、新しく使う電子機器を売れ残り
        から買うときの売り手の言い値で採算を見て（MI-74。島の値段の方が高ければ島の値段）、その値段で
        赤字なら選ばない。商人や商社の荷が売れ残り、島の値段だけが安いまま止まっている島で、買えない
        値段の自動化に替えて止まり、戻ってはまた替えるのをくり返した。"""
        defs, config = ctx.defs, ctx.config
        power = config.get("power.good")
        gap = config.get("firms.entry_gap")
        steady = config.get("firms.recipe_steady_inputs")
        yard = recycling.is_yard(defs, f)
        room = round(fac.FULL * config.get("recycling.entry_share")) if yard else 0
        finance = island.economy.finance
        demand = finance.get("demand", {})
        # 今の原料は、鉄くずを混ぜない作り方で見る（製鉄所。混ぜて減った分の鉄鉱石を、替える先の
        # 作り方で新しく要る分と取り違えない。FM-88）
        now = fac.recipe_of(defs, fac.unmixed(defs, f))["inputs"]
        # 建て増した施設は、替えた後も規模の分だけ使い、作る（段6 A3。小さく建てた施設はその
        # 大きさの分。FM-85）
        size = fac.units(f)
        made = fac.field_goods(defs, f)  # 畑を作り替えている途中の前の作物も、作っている物と見る
        wage = f.economy.get("wage", 0)
        sole = _sole_food(island, defs, f)
        filled = EntryExit._electronics_share(config, f)
        pays_ask = config.get("automation").get("pays_ask", False)
        left = island.scratch.get(ELECTRONICS_LEFT, [])  # 売れ残りの電子機器の（言い値, 量）
        out = {}
        for name, recipe in sorted(defs.facilities[f.kind]["recipes"].items()):
            if name != f.recipe and (
                sole - set(recipe["outputs"])
                or fac.switch_problem(defs, island, f, name)
                or set(recipe["inputs"]) - supplied
                or not all(g == power or any(demand.get(g, [])) for g in recipe["outputs"])
                or any(
                    _spare(finance, g) < qty * size - now.get(g, 0)
                    # 切れると止まる原料は、次の見直しまで続けて買えるかも見る（MK-61）
                    or steady
                    and not fac.runs_without(defs, f.kind, name, g)
                    and EntryExit._steady(island, ctx, g) < qty * size - now.get(g, 0)
                    for g, qty in recipe["inputs"].items()
                    if g != power and qty * size > now.get(g, 0)
                )
                or any(
                    -_spare(finance, g) < qty * size * gap
                    for g, qty in recipe["outputs"].items()
                    if g != power and g not in made and g not in (missing or ())
                )
                or any(g in (busy or ()) for g in recipe["outputs"] if g != power and g not in made)
            ):
                continue
            reach = recycling.outlook(island, defs, config, f, name) if yard else fac.FULL
            if name != f.recipe and reach <= room:
                continue  # 続けて集められるくずが足りない作り方へは替えない（回収業者。FM-88）
            probe = productivity.probe(island, defs, config, f.kind, name, (f.x, f.y), size)
            engineer_pay.copy_pay(island, defs, config, f, probe)
            grow = fac.grow_turns(defs, f.kind, name)
            priced = prices
            if grow > 0:
                # 畑の作物は取れるころの見込みの値段で比べる（掲示板 #1238 の案 A）。替えた先の
                # 作物は、自分が売りに出す分も島の流れに足して見る（#1294。大きい畑が移ると
                # 下がる）。ほかの畑が蒔いてまだ取れていない分も足す（#1349）
                own = _own_supply(defs, f, probe) if name != f.recipe else {}
                priced = {
                    **prices,
                    **{
                        g: expected_price(
                            island, g, grow, defs, config, own.get(g, 0.0), ctx.turn, f
                        )
                        for g in recipe["outputs"]
                        if g != power
                    },
                }
            costed = EntryExit._costed(priced, imports or {}, recipe)
            extra = 0  # 自動化すると新しく買う電子機器（MI-74）
            if pays_ask and AUTOMATES in recipe and name != f.recipe:
                extra = recipe["inputs"].get(ELECTRONICS, 0) * size - now.get(ELECTRONICS, 0)
            if extra > 0:
                ask = _price_to_fill(left, extra)
                costed[ELECTRONICS] = max(costed.get(ELECTRONICS, 0), ask)
            profit = variable_profit(defs, config, probe, costed, wage, rate)
            if extra > 0 and profit <= 0:
                continue  # 買える値段で赤字の自動化へは替えない（MI-74）
            if yard:
                profit = fac.scale(profit, reach)
            if filled < fac.FULL and profit > 0 and ELECTRONICS in recipe["inputs"]:
                profit = fac.scale(profit, filled)
            out[name] = profit
        return out

    @staticmethod
    def _electronics_share(config: GameConfig, f: Facility) -> int:
        """電子機器を使う作り方の施設 f が、直近（firms.price_turns ターン）に手元の電子機器で動けた
        割合の平均（1000 分の 1。MI-72）。ほかの作り方の施設と、記録のない施設は 1000。"""
        seen = f.economy.get(fac.ELECTRONICS_SEEN)
        if not seen or not config.get("automation.return_when_short")["enabled"]:
            return fac.FULL
        return sum(seen) // len(seen)

    @staticmethod
    def _steady(island: IslandState, ctx: StageContext, good: str) -> float:
        """島の施設が財 good を今より多く使うとき、次の見直しまで（firms.recipe_turns ターン）続けて
        買い足せる 1 ターンの量（1000 分の 1。MK-61）。

        市場の売りに出た量には、前のターンまでに売れ残った在庫が毎ターン入る。売りに出た量 − 買い
        たい量（_spare）で見ると、溜まった在庫を毎ターン来る量と取り違える。続けて買い足せる量は、
        次の物の和から、買えなかった量の平均を引いた物:

        - 在庫の増え方の平均（1 ターンに新しく市場に来る量 − 売れた量。減っていれば負）
        - 作り手が売れ行きに合わせて休ませている力の平均（FM-91 の記録のわけ ""）
        - 海外の商人が売れ残した量の平均（商人は毎ターン同じ量を持ってきて、残りは持ち帰る）
        - 今の在庫を、次の見直しまでのターン数に分けた量"""
        finance = island.economy.finance

        def rows(key: str) -> list[Any]:
            return finance.get(key, {}).get(good, [])

        def average(values: list[int]) -> float:
            return sum(values) / len(values) if values else 0.0

        # 売れ残りの在庫（商人の分は除く）。入にしたばかりで商人の記録が短ければ、その間だけで見る
        supply, sold, abroad = rows("supply"), rows("sold"), rows(ABROAD)
        n = min(len(supply), len(sold), len(abroad))
        held = [max(0, supply[i] - sold[i] - abroad[i]) for i in range(-n, 0)]
        growth = (held[-1] - held[0]) / (n - 1) if n > 1 else 0.0
        stock_share = held[-1] / ctx.config.get("firms.recipe_turns") if held else 0.0
        if SPARE in finance:
            resting = rows(SPARE)
        else:  # 参入が使い残しの力を見ない設定（firms.entry_spare が切）
            resting = [EntryExit._resting(island, ctx).get(good, {})]
        idle = average([row.get("", 0) for row in resting])
        return growth + stock_share + idle + average(abroad) - average(rows("shortages"))

    def _exits(self, island: IslandState, ctx: StageContext) -> None:
        settings = ctx.config.get("firms")
        rates = freight_rates.facility_rates(island, ctx.defs, ctx.config)
        actual_books = (
            {b.facility: b.items for b in island.books}
            if settings.get("exit_use_actual_margin", False)
            else None
        )
        for f in sorted(island.facilities, key=lambda f: f.id):
            if (
                f.owner != OWNER_PRIVATE
                or f.accounting != ACCOUNTING_SELF
                or is_bank(ctx.config, f)
                or is_transport(ctx.config, f)
                or services.is_services(ctx.config, f)
                or "foreclosed" in f.economy
            ):
                continue
            if not f.built:  # 商社の建て増しの工事（W-308）も、工場の工事と同じ決まりでやめる
                if f.ext.get("stalled_turns", 0) >= settings["abandon_turns"]:
                    self._abandon(island, ctx, f)
                continue
            if trade.is_trade_facility(ctx.config, f):
                continue
            if "closing" in f.economy:
                self._finish_closing(island, ctx, f)
                continue
            if contracts.is_contractor(ctx.config, f):
                # 土木業者は売上で賃金を払えない赤字か、注文も人もないのが続けば撤退する（IN-35）
                signal = contracts.exit_signal(island, ctx.config, f)
            elif stocks.is_exchange(ctx.config, f):
                # 証券取引所は手数料で賃金を払えない月が続けば撤退する（設計書 16 SM-04）
                signal = stocks.exit_signal(island, ctx.config, ctx.defs, f, ctx.turn)
                if signal:
                    stocks.state_of(island)[stocks.CLOSED] = ctx.turn
            else:
                waiting = self._group_waiting(island, ctx, f)
                signal = self._exit_signal(
                    island, ctx, f, rates.get(f.id, 0), waiting, actual_books=actual_books
                )
            if signal:
                f.economy["closing"] = ctx.turn
                f.economy["target"] = 0
                # 閉鎖に入った施設も居抜きで売りに出す。売り値のもとは今の帳簿の値打ち（FM-60）
                f.economy[receivership.SALE_BOOK] = banks.book_capital(f)
                island.log.append(LogEntry("facility_closing", fac.where(f)))

    @staticmethod
    def _exit_signal(
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        rate: int,
        waiting: bool = False,
        *,
        actual_books: dict[int, dict[str, int]] | None = None,
    ) -> bool:
        """撤退の決まりに当たったか（動かない・変動費の赤字が続く・直す採算の合わないまま設備が傷み
        きる）。動かないターンと赤字のターンを数え直す。民営の撤退と、管財人のもとの施設の取り壊し
        （FM-59）が使う。

        waiting は組で建てた原料の工場が使う工場を待っている間（FM-72）。その間は動かないターンと
        赤字のターンを数えない（買い手の工場が建つまで売れず、赤字なのは見込みのうち）。
        actual_books を渡した民営の施設は、当月の決算から実績の赤字を数える（W-296）。"""
        settings = ctx.config.get("firms")
        outputs = fac.recipe_of(ctx.defs, fac.steady(f))["outputs"]
        # 在庫を売っている間は、作るのを止めていても動かないとは数えない（回6。売れ行きの
        # 何十ターン分も作った機械工場が、在庫を売りながら 12 ターンで閉じ、島の機械が消えた）
        selling = any(stock.total(f.stock, g) > 0 for g in outputs)
        # 蒔き直した畑が育っている間も数えない（回7。W-20。作りすぎの月に人を減らした農場が、
        # 次の作物の収穫を待たずに閉じた）
        growing = bool(f.economy.get(fac.SOWN))
        idle = (
            f.economy.get("idle_turns", 0) + 1
            if f.operating_rate <= 0 and not selling and not growing
            else 0
        )
        wage = f.economy.get("wage", 0)
        prices = ship_orders.prices_for(ctx.defs, ctx.config, f, island.economy.prices)  # FX-117
        outlook = variable_profit(ctx.defs, ctx.config, f, prices, wage, rate)
        outlook = dismissal.actual_profit(f, outlook)  # 抱えた人の賃金も入れて見る（LB-43）
        sales = sum(money_of(prices.get(g, 0), q) for g, q in outputs.items())
        # 値段が変動費ちょうどの売り手は、端数でマイナスになることがあるので少し見逃す
        tolerance = to_basis(settings["exit_loss_margin"])
        poor_outlook = outlook < -part(sales, tolerance)
        loss = poor_outlook
        use_actual = actual_books is not None
        if actual_books is not None:
            items = actual_books.get(f.id)
            loss = (
                items is not None
                and not growing
                and books.operating_margin(items) < -part(items.get(books.SALES, 0), tolerance)
            )
        losing = 0
        if loss and not waiting:
            # 切り替えの前に別の物差しで数えた赤字は引き継がない。
            same_basis = use_actual == f.economy.get("loss_streak_actual", False)
            losing = 1 + (f.economy.get("loss_streak", 0) if same_basis else 0)
        if use_actual and losing:
            f.economy["loss_streak_actual"] = True
        else:
            f.economy.pop("loss_streak_actual", None)
        if waiting:
            idle = 0
        f.economy["idle_turns"] = idle
        f.economy["loss_streak"] = losing
        # 直す採算が合わないまま設備が傷みきった（回6。economy/equipment.py）
        scrap = round(ctx.config.get("equipment.scrap") * fac.FULL)
        worn_out = equipment.condition(f) < scrap and not EntryExit._repair_pays(
            island, ctx, f, rate, outlook, prices
        )
        if idle >= settings["exit_idle_turns"] or worn_out:
            return True
        if losing < settings["exit_loss_turns"]:
            return False
        # 実績が赤字続きでも、採算の見込みと次の操業資金があれば続ける。
        if not use_actual or poor_outlook:
            return True
        cash = ledger.money(island, facility_entity(f.id))
        return cash < next_payments(island, ctx.defs, ctx.config, f)

    @staticmethod
    def _repair_pays(
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        rate: int,
        outlook: int,
        prices: Mapping[str, int],
    ) -> bool:
        """設備の傷みきった施設 f が、直す採算の合う施設か。equipment.judge_as_repaired が入なら、
        直すかを決める所（市場の段の _repairs）と同じ見方（直した後の姿と、直近の平均の値段）で見る
        （FM-108）。切なら、この月の値段と今の姿の採算 outlook。"""
        config = ctx.config
        if config.get("equipment").get("judge_as_repaired", False):
            prices = average_prices(island, config.get("firms.price_turns"))
            seen = ship_orders.prices_for(ctx.defs, config, f, prices)  # FX-117
            after = equipment.as_repaired(config, f)
            wage = f.economy.get("wage", 0)
            outlook = variable_profit(ctx.defs, config, after, seen, wage, rate)
        return equipment.worthwhile(ctx.defs, config, f, outlook, prices)

    @staticmethod
    def _abandon(island: IslandState, ctx: StageContext, f: Facility) -> None:
        """進まないまま止まった民営の工事をやめる（先に受け取った設備投資補助は、借入を返せる分を
        残して政府に返し、建設資金は預金で返し、返しきれない分は貸し倒れ。買ってあった資材は国の
        倉庫へ）。"""
        entity = facility_entity(f.id)
        trade_setup.recount_missed(island, ctx.config, f)
        spare = ledger.money(island, entity) - banks.debt_of(island, entity)
        refund = min(f.ext.pop("subsidy_paid", 0), max(0, spare))
        if refund > 0:
            ledger.pay(island, entity, ledger.GOV, refund, "subsidy_refund")
        remove_facility(island, ctx, f)
        island.log.append(LogEntry("private_site_abandoned", fac.where(f)))
        stats = island.stats
        stats["firms.abandoned"] = stats.get("firms.abandoned", 0) + 1

    @staticmethod
    def _finish_closing(island: IslandState, ctx: StageContext, f: Facility) -> None:
        """閉鎖に入った施設は、在庫を売りながら居抜きで売りに出し（FM-60。買い手は参入の段の
        _sell_on_sale が探す）、売れないまま firms.sale_turns たてば、借入を預金で返し、残りを出資者
        に返してマスを空ける。返しきれなければ倒産（動かさない差し押さえ）にする。"""
        f.economy["target"] = 0
        waited = ctx.turn - f.economy["closing"]
        entity = facility_entity(f.id)
        # 次の返済を預金で払えなくなったら、売りに出すのをやめて今たたむ（売上のない施設が返済の
        # 遅れを重ねて、同じ企業の施設まで巻き込んで倒産しないように。前の閉鎖も、在庫を売り切れば
        # すぐたたんでいた）
        servable = ledger.money(island, entity) >= banks.debt_service(island, entity, ctx.turn)
        if waited < ctx.config.get("firms.sale_turns") and servable:
            return
        if ctx.config.get("firms.closing_repay").get("enabled", False):
            firm_repays_closing(island, f)
        for loan in sorted(banks.loans_by_borrower(island, entity), key=lambda x: x.id):
            amount = min(banks.outstanding(island, loan), ledger.money(island, entity))
            banks.repay(island, loan, amount)
        banks.drop_settled(island)
        if banks.debt_of(island, entity) > 0:
            bankrupt(island, ctx, f, run=False)
            return
        remove_facility(island, ctx, f)
        island.log.append(LogEntry("facility_closed", fac.where(f)))
        stats = island.stats
        stats["firms.closed"] = stats.get("firms.closed", 0) + 1

    def _foreclosures(self, island: IslandState, ctx: StageContext) -> None:
        """差し押さえた施設（管財人のもと。FM-59）の売り値を下げ、撤退の決まりに当たった施設を取り
        壊す。売り値は差し押さえたときの帳簿の値打ちから firms.sale_cut_turns ごとに下げ、下限で
        止める（economy/receivership.py）。取り壊すのは、売れないまま、動かない・変動費の赤字が
        続く・直す採算の合わないまま設備が傷みきる、のどれかに当たったときだけ（動かしていない施設は動かない
        ターンが続けば当たる）。firms.receiver_awaits_cargo が入なら、運ぶ途中の荷のある商社は荷が
        着いてから取り壊す（FM-83。_await_cargo）。"""
        config = ctx.config
        rates = freight_rates.facility_rates(island, ctx.defs, config)
        limits = receivership.limits_on(config)
        for f in sorted(island.facilities, key=lambda f: f.id):
            seized = f.economy.get(SEIZED)
            if not isinstance(seized, dict):
                continue
            # 歯止めが入（FM-78）なら、清算に移ったか閉鎖の途中で倒産した動かさない海運業も、
            # 管財人のもとの海運業と同じく船団の帳簿を付け直し、取り壊すときは船団を倉庫へ移す
            # （W-308 の 1。in_path は管財人が動かしている間だけ当たる）
            seized_ship = limits and trade_reentry.enabled(config) and trade.is_shipping(config, f)
            if trade_reentry.in_path(config, f) or seized_ship:
                # 海運業の売り値は、成約時点の船団の帳簿の残りから出す（W-308。管財中に退役した
                # 組は売り値に入れない）。帳簿の値打ちを今の船団で付け直す
                seized["book"] = banks.book_capital(f)
            if "book" not in seized:  # 管財人の前の差し押さえ: 売り値から帳簿の値打ちを戻す
                share = config.get("firms.foreclosure_price")
                seized["book"] = round(seized.get("price", 0) / share) if share else 0
            seized["price"] = receivership.price_at(
                config, seized["book"], seized["since"], ctx.turn
            )
            # 運ぶ途中の荷を待っている商社（FM-83）は、畳むと決めたので取り壊しの決まりを見直さない
            if not trade_traders.awaiting_cargo(f):
                # 歯止めが入（FM-78）なら、動かさない施設は取り壊す時に着けば、売れない在庫を
                # 持っていても取り壊す（在庫を売っている間は「動かない」に数えないので、止まった
                # まま残りうる）
                due = (
                    limits
                    and not seized.get("run")
                    and receivership.wound_up(config, seized, ctx.turn)
                )
                if not due and not self._exit_signal(island, ctx, f, rates.get(f.id, 0)):
                    continue
            if self._await_cargo(island, ctx, f):
                continue
            # 造船所の前注文は取り消し、返しきれない前払いは請求に足す（FX-60）
            ship_orders.cancel_all(island, config, f)
            # 残った在庫は国が市場の値段で引き取り、その代金も同じ順で分ける（回3。E25）
            arrears.sell_stock_to_state(island, facility_entity(f.id), f.stock)
            # 差し押さえを終えると当たらなくなる
            reentry_ship = trade_reentry.in_path(config, f) or seized_ship
            close_foreclosure(island, f)
            if reentry_ship:
                # 買い手が付かなかった海運業の船は、組のまま国の倉庫へ（W-308 の 1）
                trade_reentry.fleet_to_warehouse(island, config, f)
            take_over_stock(island, ctx, f)
            recycling.scrap_facility(island, ctx.defs, config, f)  # 残った設備の金属（FM-88）
            fac.vacate(island, f)
            freight_rates.forget(island)
            island.log.append(LogEntry("foreclosure_demolished", fac.where(f)))
            stats = island.stats
            stats["firms.demolished"] = stats.get("firms.demolished", 0) + 1

    @staticmethod
    def _await_cargo(island: IslandState, ctx: StageContext, f: Facility) -> bool:
        """取り壊しの決まりに当たった管財人の商社に運ぶ途中の荷があれば、取り壊さずに着くのを待つか
        （FM-83。W-351。firms.receiver_awaits_cargo が入のときだけ）。待つなら True。

        商社は圏の市場で買った荷の代金を約定のときに払っているので、取り壊すと、払い済みの荷が
        着いたときに受け取る商社がなく、代金なしで国の倉庫に入る（貸し手が荷の値打ちを失う）。
        待ち始めたターンを差し押さえの記録に残し、新しい仕入れを止める（手元と着いた荷は売る）。
        荷が 0 になるか、待ち始めてから firms.sale_turns たてば待たない（港の混みなどで着くのが
        遅れても待ち続けない）。"""
        config = ctx.config
        if not config.get("firms.receiver_awaits_cargo") or not trade.is_trader(config, f):
            return False
        if trade_traders.cargo_in_transit(f) <= 0:
            return False
        seized = f.economy[SEIZED]
        since = seized.get(trade_traders.AWAIT_CARGO)
        if since is None:
            seized[trade_traders.AWAIT_CARGO] = ctx.turn
            trade_traders.stop_buying(f)
            island.log.append(LogEntry("receivership_awaiting_cargo", fac.where(f)))
            stats = island.stats
            stats["firms.receiver_awaiting_cargo"] = (
                stats.get("firms.receiver_awaiting_cargo", 0) + 1
            )
            return True
        return ctx.turn - since < config.get("firms.sale_turns")

    # --- 民営工場の参入 ---------------------------------------------------------------

    def _enter(self, island: IslandState, ctx: StageContext, shops: bool | None = None) -> bool:
        """民営工場を1つ参入させる。建たなかったときは、いちばん見込みのあった作り方の建たないわけを
        economy.finance["entry_block"] に残し、わけが変わったらログで知らせる。

        shops が偽なら小売りを売る店のほか、真なら店だけを見る（店の参入は工場と別に数える。
        FM-69）。店だけの回は、工場の回の建たないわけを消さない。"""
        blocks: list[tuple[float, str, str, dict[str, Any]]] = []  # (見込み, 施設, わけ, 引数)
        entered = self._try_enter(island, ctx, blocks, shops)
        finance = island.economy.finance
        if shops and (entered or "entry_block" in finance):
            return entered  # 工場の回の建たないわけ（このターンのもの）を残す
        if entered or not blocks:
            finance.pop("entry_block", None)
            return entered
        _, kind, reason, args = pick_block(blocks)
        before = finance.get("entry_block") or {}
        finance["entry_block"] = {"facility": kind, "reason": reason, "args": args}
        if (before.get("facility"), before.get("reason")) != (kind, reason):
            island.log.append(
                LogEntry(
                    "private_entry_blocked",
                    {
                        "facility": kind,
                        "reason": f"entry_block_{reason}",
                        "reason_args": dict(args),
                    },
                )
            )
        return False

    def _try_enter(
        self,
        island: IslandState,
        ctx: StageContext,
        blocks: list[tuple[float, str, str, dict[str, Any]]],
        shops: bool | None = None,
    ) -> bool:
        """shops が None なら店も工場も、偽なら店のほか、真なら小売りを売る店だけを候補にする
        （FM-69）。"""
        defs, config = ctx.defs, ctx.config
        settings = config.get("firms")
        shelf = retail.good_of(config)
        prices = average_prices(island, settings["price_turns"])
        signals = producer_services.signal_prices(config, prices)  # 合図は定価の財の値段を見ない
        wage = island.economy.average_wage
        rates = freight_rates.facility_rates(island, defs, config)
        typical = sum(rates.values()) // len(rates) if rates else 0
        shortages = island.economy.finance.get("shortages", {})
        demand = island.economy.finance.get("demand", {})
        spare = self._spare(island, ctx)
        uses: dict[str, int] = {}
        capacity = self._capacity(island, ctx, uses=uses)
        busy = self._pipeline(island, ctx)
        supplied = self._supplied(island, ctx)
        on_sale = {g for g, h in island.economy.finance.get("supply", {}).items() if any(h)}
        expandable: dict[str, bool] = {}
        room = funds.available(island, Payer(ledger.GOV, SUBSIDIES))
        small_on = settings["small_entry"]["enabled"]  # 小さく建てる（FM-85）
        unit = small_unit(config) if small_on else fac.FULL
        candidates: list[EntryCandidate] = []
        coming = self._coming(island, ctx)
        # 組で見て採算に合う原料の工場（FM-72）: (原料の工場, 作り方, 建てる大きさ) → (見込み, 使う
        # 工場, 作り方, 原料の工場の組, 使う工場の売れる見込みの割合, 使う工場の大きさ)。小さく
        # 建てる組（FM-85）の原料の工場は組ごとに大きさが違うので、大きさも鍵にする（rank_entries）
        groups: dict[tuple[str, str, int], EntryGroup] = {}

        def add(
            kind: str, rname: str, recipe: dict[str, Any], fill: float, portion: int = fac.FULL
        ) -> None:
            if shops is not None and (shelf in recipe["outputs"]) != shops:
                return  # 店の参入と工場の参入は別の回で数える（FM-69）
            full = round_money(construction_cost(defs, kind, prices, wage))
            rate = capital_subsidy(island, kind, recipe)
            if portion != fac.FULL:  # 小さく建てる（FM-85）: 建設費はその大きさの分
                full = round_money(full * portion / fac.FULL)
            subsidy = min(part(full, rate), room)  # 先に払える分だけを補助として見る
            capital = full - subsidy
            estimate = ctx.formula("entry_return")(
                island, ctx, kind, rname, prices, typical, full_equivalent(capital, portion)
            )
            candidates.append((estimate * fill, kind, rname, capital, fill, rate, subsidy, portion))

        def viable(kind: str, rname: str, recipe: dict[str, Any], fill: float) -> bool:
            """新しい工場の工事の資材が島で手に入り、見込みの利益率 × 売れる見込みの割合が参入に
            要る利益率を超えるか。"""
            materials = defs.facilities[kind]["construction"].get("materials", {})
            if set(materials) - supplied - on_sale - set(fac.own_materials(defs, kind, rname)):
                return False  # その場で作れる資材（W-289）は手に入らなくても建てられる
            full = round_money(construction_cost(defs, kind, prices, wage))
            capital = full - min(part(full, capital_subsidy(island, kind, recipe)), room)
            estimate = ctx.formula("entry_return")(
                island, ctx, kind, rname, prices, typical, capital
            )
            return estimate * fill > self._threshold(island, ctx)

        for kind, fdef in sorted(defs.facilities.items()):
            if not private_allowed(defs, island, kind):
                continue
            for rname, recipe in sorted(fdef["recipes"].items()):
                if fac.recipe_problem(defs, island, kind, rname) is not None:
                    continue  # 鉱業資源がないか、気候で使えない（フェーズ3-2）
                if not recycling.entry_room(island, defs, config, kind, rname):
                    continue  # 回収業者と電炉などは続けて集まるくずが足りるときだけ（FM-88）
                if (
                    is_variant(rname, recipe)
                    or not recipe["outputs"]
                    or busy & set(recipe["outputs"])
                ):
                    continue  # 電子機器を使う作り方は、建ててから見直しで選ぶ
                if shops is not None and (shelf in recipe["outputs"]) != shops:
                    continue  # 店と工場は別の回で見る（FM-69）
                pay = producer_services.entry_pay(island, defs, config, kind)
                cost = unit_cost(defs, config, kind, recipe, prices, wage, engineer_wage=pay)
                portion = fac.FULL  # 小さく建てる大きさ（FM-85。全力の 1 つ分に対する 1000 分の 1）
                if shelf in recipe["outputs"]:  # 店は小売りの合図だけで見る（FM-69）
                    fill = self._shop_fill(
                        island, ctx, recipe, shortages, demand, capacity, prices, cost
                    )
                else:
                    fill = self._plant_fill(
                        island, ctx, kind, recipe, shortages, demand, capacity, signals, cost, spare
                    )
                    if small_on:  # 島に作る所がなければ、島の買いたい量に合う大きさで（FM-85）
                        fill, portion = self._small_fill(
                            defs,
                            config,
                            kind,
                            recipe,
                            fill,
                            shortages,
                            demand,
                            capacity,
                            signals,
                            cost,
                            on_sale,
                            (island, ctx) if fdef.get("urban_mine") else None,
                        )
                if fill <= 0:
                    continue  # 参入の合図（品切れか高い値段）がない
                # 建てる大きさの作り方（原料の品切れと空きは、その大きさの使う量で見る）
                used = recipe if portion == fac.FULL else fac.parted(recipe, portion)
                missing = sorted(
                    set(recipe.get("inputs", {}))
                    - set(recipe.get("optional_inputs", ()))
                    - supplied
                    - coming
                )  # 店の包装などの消耗品は、なくても動くので待たない（FM-67）
                if missing:  # 原料が島で作られていない
                    # 島で作れる原料なら、先に原料の工場を建てる（組の参入。回7 後半）
                    makers = self._makers(island, ctx, missing, supplied, busy)
                    if makers is None:
                        blocks.append((0.0, kind, "inputs_missing", {"goods": missing}))
                        continue
                    # 組の採算（FM-72）: 使う工場と原料の工場をひと組で見る。組で要る利益率を
                    # 超えれば、原料の工場をその見込みで候補にする
                    group = None
                    if not group_cooling(island, ctx, kind):
                        main = round_money(construction_cost(defs, kind, prices, wage))
                        r = group_return(
                            island, ctx, kind, rname, makers, prices, typical, main, None, portion
                        )
                        if r * fill > self._threshold(island, ctx):
                            group = (r * fill, kind, rname, makers, fill, portion)
                    for good, (mkind, mname) in sorted(makers.items()):
                        mrecipe = defs.facilities[mkind]["recipes"][mname]
                        need = group_size(defs, recipe, good, mrecipe)
                        mpart = fac.FULL
                        if portion == fac.FULL:
                            add(mkind, mname, mrecipe, min(1.0, fill * need))
                        else:  # 小さく建てる使う工場の原料の工場も、使う量に合う大きさで（FM-85）
                            mpart = maker_part(defs, mkind, need, portion, unit)
                            mfill = min(1.0, fill * need * portion / mpart)
                            add(mkind, mname, mrecipe, mfill, mpart)
                        if group is not None:
                            before = groups.get((mkind, mname, mpart))
                            if before is None or before[0] < group[0]:
                                groups[(mkind, mname, mpart)] = group
                    continue
                short = self._inputs_short(used, shortages, settings)
                if short:  # 原料が品切れ続きで、新しい工場は原料を買えない
                    # 新しい工場が採算に合うなら、原料の工場もいっしょに候補にする（組の参入を
                    # 品切れにも。2026-11-02）
                    if viable(kind, rname, recipe, fill):
                        # 国営も含めて原料の工場が工事中の原料は待つ（coming）。くずは、開いて
                        # 間もない業者がいる間も待つ（足りない量に、その業者の分がまだ入っていない）
                        waiting = self._pipeline(island, ctx, yards=True) | coming
                        for mkind, mname, mfill in self._short_makers(
                            island, ctx, used, fill, shortages, supplied, waiting
                        ):
                            mrecipe = defs.facilities[mkind]["recipes"][mname]
                            if self._inputs_capped(
                                island, ctx, mrecipe, capacity, uses, demand, expandable
                            ):
                                continue  # 原料の工場の原料に空きがなく、作り手も増やせない
                            add(mkind, mname, mrecipe, mfill)
                    blocks.append((0.0, kind, "inputs_short", {"good": short}))
                    continue
                capped = self._inputs_capped(island, ctx, used, capacity, uses, demand, expandable)
                if capped:  # 原料に空きがなく、作る施設もこれ以上建てられない
                    blocks.append((0.0, kind, "inputs_capped", {"good": capped}))
                    continue
                add(kind, rname, recipe, fill, portion)
        threshold = self._threshold(island, ctx)
        goods = supplied | on_sale  # 工事の資材を買える財
        places: dict[tuple[str, str, int], Placed | tuple[str, dict[str, Any]]] = {}

        def place(
            kind: str, rname: str, capital: int, portion: int
        ) -> Placed | tuple[str, dict[str, Any]]:
            key = (kind, rname, portion)
            if key not in places:
                places[key] = self._place(
                    island, ctx, kind, rname, capital, portion, prices, wage, goods
                )
            return places[key]

        if settings["entry_at_site"]:
            # 見込みを、建てる場所の生産性・運賃・建設費で出し直してから順位を付ける（FM-93）。
            # 場所のない候補は前の見込みのまま（建たないわけは下で残す）
            for i, (_, kind, rname, capital, fill, *rest) in enumerate(candidates):
                placed = place(kind, rname, capital, rest[-1])
                if isinstance(placed, Placed):
                    r = ctx.formula("entry_return")(
                        island,
                        ctx,
                        kind,
                        rname,
                        prices,
                        placed.freight,
                        full_equivalent(placed.capital, rest[-1]),
                        placed.pos,
                    )
                    candidates[i] = (r * fill, kind, rname, capital, fill, *rest)
        # 原料の工場の単体の売れる見込みの割合（FM-85。同じ鍵なら見込みの一番高い候補の割合）
        singles: dict[tuple[str, str, int], float] = {}
        for c in sorted(candidates) if small_on else ():
            singles[(c[1], c[2], c[7])] = c[4]
        for estimate, kind, rname, capital, fill, rate, subsidy, portion in rank_entries(
            candidates, groups
        )[:3]:
            if estimate <= threshold:
                if threshold == float("inf"):
                    blocks.append((estimate, kind, "no_bank", {}))
                else:
                    args = {"rate": estimate * 100, "need": threshold * 100}
                    blocks.append((estimate, kind, "unprofitable", args))
                break
            materials = defs.facilities[kind]["construction"].get("materials", {})
            own = set(fac.own_materials(defs, kind, rname))  # その場で作れる資材（W-289）
            unavailable = sorted(set(materials) - supplied - on_sale - own)
            if unavailable:  # 工事の資材が島で作られておらず、売りに出てもいない
                blocks.append((estimate, kind, "materials", {"goods": unavailable}))
                continue
            placed = place(kind, rname, capital, portion)
            if not isinstance(placed, Placed):
                blocks.append((estimate, kind, *placed))
                continue
            pos, freight, capital, hookup = placed
            group = groups.get((kind, rname, portion))  # 同じ大きさで見た組だけ（FM-85）
            r = 0.0
            if group is None or small_on:
                r = ctx.formula("entry_return")(
                    island,
                    ctx,
                    kind,
                    rname,
                    prices,
                    freight,
                    full_equivalent(capital, portion),
                    pos,
                )
            if group is not None:
                # 組の原料の工場は、組の見込みで見る（使う工場の建設費は今の値段で。FM-72）
                single = r
                _, gkind, gname, makers, gfill, gportion = group
                main = round_money(construction_cost(defs, gkind, prices, wage))
                own = round_money(construction_cost(defs, kind, prices, wage))
                if portion != fac.FULL:  # 小さく建てる原料の工場（FM-85）
                    own = round_money(own * portion / fac.FULL)
                extra = full_equivalent(capital - own, gportion)  # 使う工場の全力の 1 つ分に直す
                r = group_return(
                    island,
                    ctx,
                    gkind,
                    gname,
                    makers,
                    prices,
                    freight,
                    main + max(0, extra),
                    None,
                    gportion,
                )
                if small_on:
                    # 入のとき（FM-85）は、単体と組の採算をそれぞれの売れる見込みの割合で場所で
                    # 出し、良いほうを採る。採った根拠で融資の審査（組の稼ぎの見込み）と組の印も
                    # 決める（W-288 の Codex の見直し #9432。単体と組の見込みと割合を混ぜない）
                    alone = singles.get((kind, rname, portion), fill)
                    if single * alone >= r * gfill:
                        group, r, fill = None, single, alone
                    else:
                        fill = gfill
            if r * fill <= threshold:
                args = {"rate": r * fill * 100, "need": threshold * 100}
                blocks.append((estimate, kind, "unprofitable_site", args))
                continue
            # 大きな店の出店の規制（回7。禁止か、許可制で許されていない）
            blocked = retail.entry_block(island, defs, config, kind, pos, ctx.turn)
            if blocked is not None:
                blocks.append((estimate, kind, blocked, {}))
                continue
            maker = self._group_maker(island, ctx, kind)
            prefer = None if maker is None else companies.private_firm_of(island, maker)
            share = None
            if group is not None:
                main = round_money(construction_cost(defs, group[1], prices, wage))
                share = group_earnings(
                    island, ctx, group[1], group[2], group[3], prices, freight, main, group[5]
                )
            failure = self._build(
                island,
                ctx,
                kind,
                rname,
                pos,
                capital,
                prices,
                freight,
                (rate, subsidy),
                prefer=prefer,
                earnings=share,
                portion=portion,
                hookup=hookup,
            )
            if failure is None:
                built = island.facilities[-1]
                until = ctx.turn + self._build_turns(built, ctx) + settings["price_turns"]
                if group is not None:  # 組の原料の工場: 使う工場が続くまで撤退を数えない
                    built.ext[GROUP_FOR] = {
                        "kind": group[1],
                        "recipe": group[2],
                        "until": until,
                    }
                elif maker is not None:  # 組の使う工場が建ち始めた
                    link = maker.ext[GROUP_FOR]
                    link["partner"] = built.id
                    link["until"] = until
                return True
            blocks.append((estimate, kind, failure[0], failure[1]))
        return False

    @staticmethod
    def _build_turns(f: Facility, ctx: StageContext) -> int:
        """施設 f の工事のターン数（空き地の造成があれば延ばした分も）。"""
        total = f.ext.get("build_total")
        if total:
            return -(-int(total) // fac.FULL)
        return int(ctx.defs.facilities[f.kind]["construction"]["turns"])

    @staticmethod
    def _group_maker(island: IslandState, ctx: StageContext, kind: str) -> Facility | None:
        """使う工場 kind を待っている、組で建てた原料の工場（まだ使う工場が建ち始めていないもの。
        FM-72）。"""
        for f in sorted(island.facilities, key=lambda f: f.id):
            link = f.ext.get(GROUP_FOR)
            if link and link.get("kind") == kind and "partner" not in link:
                return f
        return None

    @staticmethod
    def _group_waiting(island: IslandState, ctx: StageContext, f: Facility) -> bool:
        """f が組で建てた原料の工場で、使う工場が動き出すのを待っている間か（FM-72）。使う工場が
        動き出すか、なくなれば印を消す。期限（原料の工場の工事 + firms.price_turns までに使う工場の
        工事が始まらないか、始まってから使う工場の工事 + firms.price_turns）を過ぎれば組を解き、
        いつもの撤退に戻す（島に解いたターンを残す）。"""
        link = f.ext.get(GROUP_FOR)
        if not link:
            return False
        partner = link.get("partner")
        if partner is not None:
            other = next((x for x in island.facilities if x.id == partner), None)
            if other is None:
                f.ext.pop(GROUP_FOR, None)  # 使う工場が工事をやめた
                island.economy.finance.setdefault(GROUP_FAILED, {})[link["kind"]] = ctx.turn
                return False
            if other.built and other.operating_rate > 0:
                f.ext.pop(GROUP_FOR, None)  # 組が揃って動き出した
                return False
        if ctx.turn > link["until"]:
            f.ext.pop(GROUP_FOR, None)
            island.economy.finance.setdefault(GROUP_FAILED, {})[link["kind"]] = ctx.turn
            island.log.append(
                LogEntry(
                    "group_entry_dissolved",
                    fac.where(f),
                )
            )
            return False
        return True

    def _invest(self, island: IslandState, ctx: StageContext, offices: bool = False) -> None:
        """設備投資（W-186 回3）: 売り逃しが続いた民営の施設が、その場で建て増す。offices が真なら
        企業向けサービスの事業所だけ、偽ならほかの施設だけを見る。

        全力の近くで動いて売り切れ、それでも売り逃した月（market の record_missed）が直近
        firms.invest_turns ターンのうち半分以上あれば、売り逃した量の平均 ÷ 建て増す1つ分の産出を
        売れると見込む割合にする。式 entry_return（そのマスの生産性と運賃、建て増した後の設備の傷み
        の分は1つ分）× その割合が、参入に要る利益率（_threshold）を超えれば、持ち主の出資と銀行の
        建設資金で1つ建て増す（_build。今の設備を直す採算が合わない施設は先に直すので建て増さない）。
        新しい土地は要らない。工場ごとに1ターン1つまでで、建て増しの工事中と、建ってから
        firms.price_turns ターンの間、同じ財を作る民営の工事がある間は見ない（売り出した後の売れ
        行きを見てから決める。新しい工場の参入と同じ品切れに二重に投資しない）。
        """
        defs, config = ctx.defs, ctx.config
        threshold = self._threshold(island, ctx)
        if threshold == float("inf"):
            return
        settings = config.get("firms")
        turns = settings["invest_turns"]
        step = round_money(config.get("market.target_step") * fac.FULL + 0.5)  # 直す途中の幅
        recent = ctx.turn - settings["price_turns"]
        prices = average_prices(island, settings["price_turns"])
        wage = island.economy.average_wage
        rates = freight_rates.facility_rates(island, defs, config)
        shortages = island.economy.finance.get("shortages", {})
        uses: dict[str, int] = {}
        capacity = self._capacity(island, ctx, uses=uses)
        demand = island.economy.finance.get("demand", {})
        building = {
            g
            for x in island.facilities
            if is_private_site(x)
            for g in defs.facilities[x.kind]["recipes"][x.recipe]["outputs"]
        }
        supplied = self._supplied(island, ctx)
        on_sale = {g for g, h in island.economy.finance.get("supply", {}).items() if any(h)}
        shop = services.staff_by_tile(island, config)
        expandable: dict[str, bool] = {}
        for f in sorted(island.facilities, key=lambda x: x.id):
            if producer_services.is_office(config, f.kind) != offices:
                continue
            history = f.economy.get(MISSED, [])
            if len(history) < turns or sum(1 for m in history if m > 0) * 2 < turns:
                continue
            if f.owner != OWNER_PRIVATE or not f.built or not is_self_supporting(f):
                continue
            if "closing" in f.economy or "foreclosed" in f.economy or not fac.on_map(f):
                continue
            if f.economy.get("entered", -(10**9)) > recent or fac.pending_expansions(island, f):
                continue
            # 小さく建てた施設（FM-85）は、全力の 1 つ分に届くまで、売り逃した分だけ大きくなる
            small = fac.PART in f.ext and fac.size_of(f) == 1 and fac.part_of(f) < fac.FULL
            if not small and fac.size_of(f) >= fac.max_size(defs, f.kind):
                continue
            if not recycling.entry_room(island, defs, config, f.kind, f.recipe):
                continue  # 回収業者と電炉などは続けて集まるくずが足りるときだけ建て増す（FM-88）
            recipe = defs.facilities[f.kind]["recipes"][f.recipe]
            if building & set(recipe["outputs"]):
                continue
            rate = rates.get(f.id, 0)
            # 今の設備を直す採算が合わない・直しきれていない施設は、先に直す（増やさない）
            profit = variable_profit(defs, config, f, prices, f.economy.get("wage", wage), rate)
            if equipment.has_equipment(defs, config, f) and (
                not equipment.worthwhile(defs, config, f, profit, prices)
                or equipment.condition(f) + step < equipment.level(config, f)
            ):
                continue
            portion = fac.FULL  # 建て増す大きさ（FM-85。全力の 1 つ分に対する 1000 分の 1）
            if small:
                portion, fill = small_growth(f, history, small_unit(config))
            else:
                fill = min(1.0, sum(history) / len(history) * fac.size_of(f) / fac.FULL)
            used = recipe if portion == fac.FULL else fac.parted(recipe, portion)
            fill = self._with_room(island, ctx, f.kind, used, fill)
            if fill <= 0:
                continue  # 回収業者: 今の業者でもうくずを集めきれる（FM-88）
            if self._inputs_short(used, shortages, settings) or self._inputs_capped(
                island, ctx, used, capacity, uses, demand, expandable
            ):
                continue
            materials = defs.facilities[f.kind]["construction"].get("materials", {})
            if set(materials) - supplied - on_sale - set(fac.own_materials(defs, f.kind, f.recipe)):
                continue
            need = fac.by_part(fac.workers_needed(defs, f.kind), portion)
            radius = fac.commute_radius(defs, config, f.kind)
            if small:  # 小さく建てた施設は建て増しの場所の一覧に入らない（_expansion_spots）
                if self._idle_near(island, defs, (f.x, f.y), radius, shop) * 2 < need:
                    continue  # 通勤圏に雇える人が足りない
            else:
                spots = self._expansion_spots(island, ctx, f.kind, f.recipe, need, radius, shop)
                if (f.x, f.y) not in spots:
                    continue  # 通勤圏に雇える人が足りない
            full = round_money(construction_cost(defs, f.kind, prices, wage))
            if portion != fac.FULL:
                full = round_money(full * portion / fac.FULL)
            part_rate = capital_subsidy(island, f.kind, recipe)
            room = funds.available(island, Payer(ledger.GOV, SUBSIDIES))
            subsidy = min(part(full, part_rate), room)
            capital = full - subsidy
            estimate = ctx.formula("entry_return")(
                island,
                ctx,
                f.kind,
                f.recipe,
                prices,
                rate,
                full_equivalent(capital, portion),
                (f.x, f.y),
            )
            if estimate * fill <= threshold:
                continue
            failure = self._build(
                island,
                ctx,
                f.kind,
                f.recipe,
                (f.x, f.y),
                capital,
                prices,
                rate,
                (part_rate, subsidy),
                portion=portion,
            )
            if failure is None:
                building |= set(recipe["outputs"])
                island.stats["firms.invested"] = island.stats.get("firms.invested", 0) + 1

    def _raise_grades(self, island: IslandState, ctx: StageContext) -> None:
        """民営の農場の集約（W-190。FM-52）: 作り方を見直す周期（firms.recipe_turns）ごとに、次の
        段階に上げたときの「浮く賃金 ＋ 増える収穫の売上 − 増える燃料・化学品 − 機械の傷み」を建設費
        で割ったもうけ率が、参入に要る利益率（_threshold）を超えれば、持ち主の出資と銀行の建設資金で
        上げる（_build。お金の出どころと審査は建て増しと同じ）。賃金が安く人が余る島ではもうけ率が
        足りず機械化しない。銀行がない島は利益率が出ないので上げない。段階を上げる工事の間は見ない。

        増える収穫の売上は、市場が引き取れる分だけ見込む。直近の買いたい量の平均から、今ある施設の
        全力の産出と、上げている途中の農場（や今ターン上げると決めた農場）の増える分を引いた余地
        が、増える収穫に足りなければ、足りない割合の売上は見込まない（みなが同じ値段を見て一斉に
        上げ、売れ残りで潰れるのを避ける）。FM-99 が入なら、浮く賃金も売れる分だけ見込む。"""
        defs, config = ctx.defs, ctx.config
        threshold = self._threshold(island, ctx)
        if threshold == float("inf"):
            return
        settings = config.get("firms")
        recent = ctx.turn - settings["price_turns"]
        prices: dict[str, int] | None = None
        supplied: set[str] = set()
        on_sale: set[str] = set()
        rates: dict[int, int] = {}
        room: dict[str, int] = {}
        shortages = island.economy.finance.get("shortages", {})
        for f in sorted(island.facilities, key=lambda x: x.id):
            steps = fac.grade_steps(defs, f.kind)
            if (
                not steps
                or f.owner != OWNER_PRIVATE
                or not f.built
                or not is_self_supporting(f)
                or (ctx.turn + f.id) % settings["recipe_turns"]
                or "closing" in f.economy
                or "foreclosed" in f.economy
                or not fac.on_map(f)
                or f.economy.get("entered", -(10**9)) > recent
                or fac.PART in f.ext  # 小さく建てた農場は全力の 1 つ分に届いてから（FM-85）
                or fac.grade_problem(defs, island, f, private=True) is not None
            ):
                continue
            if prices is None:
                prices = average_prices(island, settings["price_turns"])
                supplied = self._supplied(island, ctx)
                on_sale = {g for g, h in island.economy.finance.get("supply", {}).items() if any(h)}
                rates = freight_rates.facility_rates(island, defs, config)
                room = self._market_room(island, ctx)
            grade = fac.grade_of(f)
            step = steps[grade]
            upper = fac.regrade(defs, f.kind, f.recipe, grade + 1)
            if set(step["materials"]) - supplied - on_sale:
                continue  # 機械や用水路の資材が島で作られておらず、売りに出てもいない
            above = defs.facilities[f.kind]["recipes"][upper]
            if set(above["inputs"]) - supplied:
                continue  # 燃料や化学品が島で手に入らない
            if settings["grade_checks"] and self._inputs_short(above, shortages, settings):
                continue  # 燃料や化学品が品切れ続き（参入と同じ見方。FM-92）
            rate = rates.get(f.id, 0)
            estimate = self._grade_estimate(island, ctx, f, upper, step, prices, rate, room)
            if estimate.annual_return <= threshold:
                continue
            failure = self._build(
                island,
                ctx,
                f.kind,
                f.recipe,
                (f.x, f.y),
                estimate.capital,
                prices,
                rate,
                grade=(grade + 1, estimate.earnings),
                grade_part=estimate.part,
                price_earnings=estimate.price_earnings,
            )
            if failure is None:
                stats = island.stats
                stats["firms.graded"] = stats.get("firms.graded", 0) + 1
                for g, extra in self._extra_outputs(defs, f, upper, step).items():
                    room[g] = room.get(g, 0) - extra

    @staticmethod
    def _grade_cost(
        defs: Defs, f: Facility, step: dict[str, Any], prices: dict[str, int], wage: int
    ) -> float:
        """段階を上げる工事の費用（資材の代金と、工事の人手の賃金）。"""
        materials = sum(prices.get(g, 0) * q / QUANTITY_SCALE for g, q in step["materials"].items())
        labor = defs.facilities[f.kind]["construction"].get("labor", 0)
        return materials + labor * step["turns"] * wage

    def _grade_return(
        self,
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        upper: str,
        step: dict[str, Any],
        prices: dict[str, int],
        rate: int,
        room: dict[str, int] | None = None,
    ) -> tuple[float, int]:
        """段階工事の年のもうけ率と、工事後の変動費の利益。"""
        estimate = self._grade_estimate(island, ctx, f, upper, step, prices, rate, room)
        return estimate.annual_return, estimate.earnings

    @staticmethod
    def _grade_part(config: GameConfig, future: dict[str, int], sales: dict[str, int]) -> int:
        """産出のうち最も売れる割合に、操業目標の 1 刻み分の余裕をみる（FM-104）。"""
        used = max((fac.ratio(sales.get(g, 0), q) for g, q in future.items() if q > 0), default=0)
        extra = round_money(config.get("market.target_step") * fac.FULL + 0.5)
        return max(1, min(fac.FULL, used + extra))

    def _grade_estimate(
        self,
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        upper: str,
        step: dict[str, Any],
        prices: dict[str, int],
        rate: int,
        room: dict[str, int] | None = None,
    ) -> GradeEstimate:
        """段階を上げたときの年のもうけ率: (増える変動費の利益の1年分 − 足す資材の傷みの1年分) ÷
        工事の費用と、上げた後の変動費の利益（銀行の審査に使う）。上げた後の農場は、機械が新品で、
        畑がみな上の段階の同じ作物の作り方で動く。room（財ごとの市場の余地。_market_room）を渡すと、
        増える収穫のうち市場が引き取れない割合の売上は、もうけに数えない。FM-99 が入なら、
        工事の前後とも売れる量に応じた利益で採算と返済を見る。firms.grade_checks が入なら、
        もうけ率は法人税を引いた後（FM-92）。"""
        defs, config = ctx.defs, ctx.config
        wage = f.economy.get("wage", island.economy.average_wage)
        now = variable_profit(defs, config, f, prices, wage, rate)
        after = self._graded(f, upper, step)
        later = variable_profit(defs, config, after, prices, wage, rate)
        expected_sales = config.get("firms.grade_expected_sales")
        portion = price_earnings = None
        if expected_sales:
            current = fac.outputs_of(defs, fac.steady(f))
            future = fac.outputs_of(defs, after)
            expected = f.economy.get("expected", {})
            target = f.economy.get("target", fac.FULL)
            sales = {}
            for g, full in current.items():
                qty = expected.get(g, fac.scale(full, target))
                qty += offtake.committed_extra(island, f, g) + trade_traders.contract_taken(f, g)
                sales[g] = max(0, min(full, qty))
            now = self._profit_at_sales(now, current, sales)
            for g, extra in self._extra_outputs(defs, f, upper, step).items():
                accepted = extra if room is None else max(0, min(extra, room.get(g, 0)))
                sales[g] = sales.get(g, 0) + accepted
            later = self._profit_at_sales(later, future, sales)
            if f.owner == OWNER_PRIVATE and step["machines"] and config.get("firms.grade_by_use"):
                portion = self._grade_part(config, future, sales)
            drop = config.get("loans.grade_price_drop")
            if f.owner == OWNER_PRIVATE and drop > 0:
                # BK-60: 同じ売れ行きで産出の値段だけ下げる。原料は産出と同じ財でも元の値段。
                low = prices | {
                    g: round_money(prices[g] * (1 - drop)) for g in future if g in prices
                }
                profit = variable_profit(defs, config, after, low, wage, rate, fuel_prices=prices)
                price_earnings = self._profit_at_sales(profit, future, sales)
        gain = later - now
        if not expected_sales and room is not None:
            for g, extra in self._extra_outputs(defs, f, upper, step).items():
                unsold = extra - max(0, min(extra, room.get(g, 0)))
                value = money_of(prices.get(g, 0), unsold)
                gain -= value - freight_rates.fee(value, rate, g)
        worn = sum(
            money_of(prices.get(g, 0), q) * equipment.wear_rate(config, g)
            for g, q in step["materials"].items()
        )
        cost = self._grade_cost(defs, f, step, prices, wage)
        capital = round_money(cost)
        if portion is not None:
            capital = fac.scale(capital, portion)
            cost = cost * portion / fac.FULL
            worn = worn * portion / fac.FULL
        keep = 1.0
        if config.get(
            "firms.grade_checks"
        ):  # 参入の見込み（entry_return）と同じく税引き後（FM-92）
            keep -= island.policy.corporate_tax / BASIS
        if cost <= 0:
            annual_return = float("inf") if gain > 0 else 0.0
        else:
            annual_return = (gain * YEAR - worn) * keep / cost
        return GradeEstimate(annual_return, later, capital, portion, price_earnings)

    @staticmethod
    def _profit_at_sales(profit: int, outputs: dict[str, int], sales: dict[str, int]) -> int:
        """操業目標と同じく、売れる割合が最大の財に合わせる。割合は丸めず、利益で切り捨てる。"""
        sold, full = 0, 1
        for g, qty in outputs.items():
            amount = min(qty, sales.get(g, 0))
            if qty > 0 and amount * full > sold * qty:
                sold, full = amount, qty
        return profit * sold // full

    @staticmethod
    def _graded(f: Facility, upper: str, step: dict[str, Any]) -> Facility:
        """段階を上げた後の農場（機械が新品で、畑がみな上の段階の同じ作物の作り方で動く）。"""
        economy = {
            k: v for k, v in f.economy.items() if k not in (fac.FIELDS, fac.SOWN, fac.MACHINES)
        }
        return replace(f, recipe=upper, ext={**f.ext, fac.GRADE: step["grade"]}, economy=economy)

    @classmethod
    def _extra_outputs(
        cls, defs: Defs, f: Facility, upper: str, step: dict[str, Any]
    ) -> dict[str, int]:
        """段階を上げて増える、全力の1ターンの産出（財ごと。増えない財は含めない）。"""
        now = fac.outputs_of(defs, fac.steady(f))
        later = fac.outputs_of(defs, cls._graded(f, upper, step))
        return {g: q - now.get(g, 0) for g, q in later.items() if q > now.get(g, 0)}

    def _market_room(self, island: IslandState, ctx: StageContext) -> dict[str, int]:
        """財ごとの、市場が新たに引き取れる量の目安: 直近の買いたい量の平均 − 動いている施設の
        全力の産出 − 段階を上げている途中の農場の、上がり終えたら増える産出。"""
        defs = ctx.defs
        demand = island.economy.finance.get("demand", {})
        room = {g: sum(h) // len(h) for g, h in demand.items() if h}
        productivity = ctx.config.get("firms.grade_expected_sales")
        for g, q in self._capacity(island, ctx, with_productivity=productivity).items():
            room[g] = room.get(g, 0) - q
        for site in island.facilities:
            target_id = fac.expansion_of(site)
            if target_id is None or fac.GRADE_TO not in site.ext:
                continue
            farm = next((x for x in island.facilities if x.id == target_id), None)
            if farm is None:
                continue
            grade = int(site.ext[fac.GRADE_TO])
            step = fac.grade_steps(defs, farm.kind)[grade - 1]
            upper = fac.regrade(defs, farm.kind, farm.recipe, grade)
            for g, extra in self._extra_outputs(defs, farm, upper, step).items():
                room[g] = room.get(g, 0) - extra
        return room

    @staticmethod
    def _fill(
        recipe: dict[str, Any],
        shortages: dict[str, list[int]],
        demand: dict[str, list[int]],
        capacity: dict[str, int],
        prices: dict[str, int],
        cost: int,
        settings: dict[str, Any],
        spare: dict[str, list[dict[str, int]]] | None = None,
    ) -> float:
        """新しい工場が売れると見込む割合（0 なら参入の合図がない）。

        値段が原価の firms.cost_ratio 倍を超える財は、直近の買いたい量の平均を、今ある施設と新しい
        工場の全力の産出の合計で割った割合（1まで）だけ売れると見る（買い手の少ない財や、売り買いが
        なくて値段が前のままの財で、売れない工場が建たないように）。品切れが合図の財は、直近の足りない
        量の平均を全力の産出で割った割合（1まで）だけ売れると見る（工事が重なったときだけの品不足で、
        大きな工場が建たないように）。

        spare（FM-91。firms.entry_spare が入のときの記録 SPARE）を渡すと、今ある施設が新しい工場
        にも当たるわけ（_spare_for）で使い残した力を見る。使い残しが新しい工場の全力の
        firms.entry_gap 倍以上のターンが firms.shortage_turns 以上あれば値段の合図を見ず（今の作り手
        が作る量を増やせば足りる。新しい工場も同じわけで動けない）、品切れの合図はターンごとの足りない
        量から使い残しを引いて見る。
        """
        best = 0.0
        for g, qty in recipe["outputs"].items():
            history = shortages.get(g, [])
            gap = settings["entry_gap"] * qty
            idle = [] if spare is None else EntryExit._spare_for(recipe, spare.get(g, []))
            held = sum(1 for q in idle if q >= gap) >= settings["shortage_turns"]
            wanted = demand.get(g, [])
            if prices.get(g, 0) > settings["cost_ratio"] * cost and wanted and not held:
                share = sum(wanted) / len(wanted) / (capacity.get(g, 0) + qty)
                best = max(best, min(1.0, share))
            if idle and history:
                # 記録の末尾をそろえる（入にしたばかりで使い残しの記録が短ければ、前は 0 とみる）
                idle = ([0] * len(history) + idle)[-len(history) :]
                history = [max(0, short - q) for short, q in zip(history, idle, strict=True)]
            if sum(1 for short in history if short >= gap) >= settings["shortage_turns"]:
                best = max(best, min(1.0, sum(history) / len(history) / qty))
        return best

    @staticmethod
    def _small_fill(
        defs: Defs,
        config: GameConfig,
        kind: str,
        recipe: Mapping[str, Any],
        fill: float,
        shortages: dict[str, list[int]],
        demand: dict[str, list[int]],
        capacity: dict[str, int],
        prices: dict[str, int],
        cost: float,
        on_sale: frozenset[str] | set[str] = frozenset(),
        yard: tuple[IslandState, StageContext] | None = None,
    ) -> tuple[float, int]:
        """小さく建てる（FM-85）ときの売れる見込みの割合と大きさ（全力の 1 つ分の 1000 分の 1）。
        全力の工場の売れる見込みの割合 fill が品切れの合図の敷居（firms.entry_gap）に届かず、島に
        作り方の産出物を作る所がなく、島の買いたい量・足りない量に合う大きさ（small_part）が全力の
        1 つ分に届かなければ、その大きさの作り方で _fill を出す。小さく建てても売れる見込みが大きく
        ならなければ、全力の (fill, 1000) のまま。

        全力の工場が半分以上売れる島では小さく建てない（費用はみな大きさに比例し、規模の経済を
        入れていないので、比べると小さいほうがいつも見合ってしまい、全力の工場の参入を小さな工場が
        置き換えて、島の産出が減った。12-20 の短い試し）。

        産出物のどれかが島の市場で直近 firms.price_turns ターンに売りに出ていた（on_sale。海外の
        商人・商社・国の倉庫の売りも数える）なら、足りない量（買いたい量 − 売りに出た量）だけで見る
        （5 版）: 大きさは足りない量に合わせ、売れる見込みは品切れの合図（足りない量が小さな大きさの
        産出の firms.entry_gap 以上のターンが firms.shortage_turns 以上）だけで出す。値段の合図は
        売りに出た量を引かない買いたい量で見るので、輸入の出回っている品では使わない。3 版は買いたい
        量に合う大きさで建て、輸入の出回っている品で島の買い手が足りずに売れ残り、90 ターンの記録
        （2 つの種）で機械の工場の 3 分の 1（71 のうち 24）・建材の工場の 7 割（39 のうち 28）が
        倒れた。4 版は売りに出ている品には小さく建てなかったが、輸入が買いたい量の半分に届かない島の
        衣料も止め、32 本の測りで衣料の線に届かなかった。小さく建てても半分売れない大きさでも、
        小さくする（4 版の初めの形はそこでやめたが、衣料の無い島で値段が上がり続けたので外した。
        設計書 05-firms の FM-85 の説明）。

        今ある施設の使い残しの力（FM-91）は渡さない。小さく建てるのは島に作る所がないときだけなので、
        記録に残っているのは閉じた施設の分だけになる。

        yard（島と段）を渡すと、回収業者の見方（_yard_fill。FM-88）で割合を出す。"""
        settings = config.get("firms")
        if fill >= settings["entry_gap"]:
            return fill, fac.FULL
        # 島で売りに出ている品（輸入を含む）があれば、足りない量だけで見る（5 版）
        wanted = {} if on_sale & set(recipe["outputs"]) else demand
        portion = small_part(defs, kind, recipe, shortages, wanted, capacity, small_unit(config))
        if portion is None:
            return fill, fac.FULL
        parted = fac.parted(recipe, portion)
        if yard is not None:
            small = EntryExit._yard_fill(*yard, parted, shortages, wanted, prices, cost)
        else:
            small = EntryExit._fill(parted, shortages, wanted, capacity, prices, cost, settings)
        if small <= fill:
            return fill, fac.FULL
        return small, portion

    @staticmethod
    def _capacity(
        island: IslandState,
        ctx: StageContext,
        side: str = "outputs",
        *,
        with_productivity: bool = False,
        uses: dict[str, int] | None = None,
    ) -> dict[str, int]:
        """財ごとの、動いている施設（閉鎖中・差し押さえ中と、国が休止にした施設 FM-102 を除く）の
        全力の産出（side が "inputs" なら使う量）の合計。設備が傷んだ施設は、傷んだ分を除いて数える
        （回6）。回収業者は、続けて集められるくずで動ける割合の分だけ数える（FM-88。
        recycling.outlook。全力で数えると、くずが集まらないのに電炉が建つ。たまった量 × reach で
        数えると、たまった分を集め終えた後のくずの足りなさが見えない。ネオンの見直し #9589）。"""
        total: dict[str, int] = {}
        # 参入と建て増しでは、同じ作り方と傷みで原料の量も一緒に数える。
        sides = [(side, total)]
        if uses is not None:
            sides.append(("inputs", uses))
        for f in island.facilities:
            if not f.built or is_shut(f):
                continue
            worn = fac.equipment_cap(f)
            if recycling.is_yard(ctx.defs, f):
                worn = min(worn, recycling.outlook(island, ctx.defs, ctx.config, f))
            # 段階工事の余地だけ、増産分と同じく施設の生産性を含める（FM-99）。
            recipe = None
            for key, totals in sides:
                if with_productivity and key == "outputs":
                    amounts = fac.outputs_of(ctx.defs, f)
                else:
                    if recipe is None:
                        recipe = fac.recipe_of(ctx.defs, f)
                    amounts = recipe.get(key, {})
                for g, qty in amounts.items():
                    totals[g] = totals.get(g, 0) + fac.scale(qty, worn)
        return total

    @staticmethod
    def _opening(
        island: IslandState, ctx: StageContext, good: str, kinds: Callable[[Facility], bool]
    ) -> list[tuple[int, int | None]]:
        """kinds に当たる施設のうち、工事中と動き出して firms.price_turns ターンたたない施設の、
        財 good の全力の量（1000 分の 1）と動き出したターン（工事中は None）。国営も数える。"""
        recent = ctx.turn - ctx.config.get("firms.price_turns")
        out: list[tuple[int, int | None]] = []
        for f in island.facilities:
            if is_shut(f) or not kinds(f):
                continue
            qty = fac.recipe_of(ctx.defs, f)["outputs"].get(good, 0)
            if not qty:
                continue
            if not f.built:
                out.append((qty, None))
                continue
            opened = max(f.economy.get("entered", -(10**9)), f.ext.get(fac.FINISHED, -(10**9)))
            if opened > recent:
                out.append((qty, opened))
        return out

    @staticmethod
    def _shop_pending(island: IslandState, ctx: StageContext) -> list[tuple[int, int | None]]:
        """小売りを売る店のうち、工事中と開いて firms.price_turns ターンたたない店の、全力の量
        （1000 分の 1）と開いたターン（工事中は None）。国営も数える。"""
        return EntryExit._opening(
            island,
            ctx,
            retail.good_of(ctx.config),
            lambda f: retail.sells_retail(ctx.defs, ctx.config, f),
        )

    @staticmethod
    def _shop_stalled(island: IslandState, ctx: StageContext) -> bool:
        """小売りを売る店の工事のうち、資材が足りないか前のターンに進まなかったものがあるか。"""
        return any(
            not f.built
            and retail.sells_retail(ctx.defs, ctx.config, f)
            and (f.ext.get("waiting") or f.ext.get("stalled_turns"))
            for f in island.facilities
        )

    @staticmethod
    def _queued_fill(
        ctx: StageContext,
        good: str,
        qty: int,
        pending: list[tuple[int, int | None]],
        wanted: float,
        running: int,
        shortages: dict[str, list[int]],
        prices: dict[str, int],
        cost: int,
    ) -> float:
        """工事と開店を待たずに参入を見る施設（店 FM-69・回収業者 FM-88）が、財 good を全力で qty
        売れると見込む割合（0 なら参入の合図がない）。合図から、工事中と動き出して間もない施設
        （pending）の分を引く。

        値段が原価の firms.cost_ratio 倍を超えていれば、（買いたい量 wanted − 動いている施設の全力
        running − 工事中の施設の全力）÷ 新しい施設の全力。足りない量が合図なら、ターンごとの足りない
        量から、工事中の施設と、そのターンにはまだ動き出していなかった施設の全力を引いた残りが、
        firms.shortage_turns ターン以上 新しい施設の全力の firms.entry_gap 倍を超えたとき、その平均
        ÷ 新しい施設の全力（動き出した後のターンの足りない量には、その施設の売った分がもう入って
        いるので引かない）。どちらも 1 まで。"""
        settings = ctx.config.get("firms")
        building = sum(q for q, opened in pending if opened is None)
        best = 0.0
        if prices.get(good, 0) > settings["cost_ratio"] * cost and wanted:
            best = max(best, min(1.0, (wanted - running - building) / qty))
        raw = shortages.get(good, [])
        history = []
        for k, short in enumerate(raw):
            turn = ctx.turn - (len(raw) - 1 - k)  # 足りない量を記録したターン（最後が今のターン）
            coming = sum(q for q, opened in pending if opened is None or opened >= turn)
            history.append(max(0, short - coming))
        gap = settings["entry_gap"] * qty
        if history and sum(1 for q in history if q >= gap) >= settings["shortage_turns"]:
            best = max(best, min(1.0, sum(history) / len(history) / qty))
        return best

    @staticmethod
    def _shop_fill(
        island: IslandState,
        ctx: StageContext,
        recipe: dict[str, Any],
        shortages: dict[str, list[int]],
        demand: dict[str, list[int]],
        capacity: dict[str, int],
        prices: dict[str, int],
        cost: int,
    ) -> float:
        """新しい店が売れると見込む割合（FM-69。0 なら参入の合図がない）。同じ財の店の工事や開店を
        待たず、合図から工事中と開いて間もない店の分を引く（_queued_fill。買いたい量は直近の平均、
        足りない量は屋台と小さな店から買った量）。合図は小売りの財だけで見る。"""
        good = retail.good_of(ctx.config)
        if EntryExit._shop_stalled(island, ctx):
            return 0.0  # 資材が入らず止まった店の工事があれば、次の店は着工しない
        wanted = demand.get(good, [])
        return EntryExit._queued_fill(
            ctx,
            good,
            recipe["outputs"][good],
            EntryExit._shop_pending(island, ctx),
            sum(wanted) / len(wanted) if wanted else 0,
            capacity.get(good, 0),
            shortages,
            prices,
            cost,
        )

    @staticmethod
    def _yard_fill(
        island: IslandState,
        ctx: StageContext,
        recipe: Mapping[str, Any],
        shortages: dict[str, list[int]],
        demand: dict[str, list[int]],
        prices: dict[str, int],
        cost: float,
    ) -> float:
        """新しい回収業者が売れると見込む割合（FM-88。0 なら参入の合図がない）。店（FM-69）と同じく
        前の業者の工事や開店を待たず、合図から動いている業者と工事中・開いて間もない業者の分を引く
        （_queued_fill）。業者は電炉 1 つの使う量の 4 分の 1 ほどと小さく、1 つ建つごとに待つと 9
        ターンに 1 つしか増えない（くずがあり電炉が空いていても、集める力が何十ターンも足りない）。
        今の業者の全力を引いてあるので、使い残しの力（FM-91）は見ない。

        買いたい量は、直近の平均と、くずが足りれば使い手が使う量（recycling.needed）の大きいほう。
        くずの足りない電炉は、動けた割合に market.target_step を足した分までしか注文しないので
        （operating_target）、買いたい量の記録には、足りない分がほとんど出ない。

        集められるくずも同じ引き方で見る: 続けて集められる量から、今の業者の全力と工事中の業者の
        全力を引いた残りまでしか集められないと見込む（recycling.room_for。ネオンの見直し #9778）。

        資材を待って止まった業者の工事があっても、次の業者を止めない（店は止める）。工事中の業者の
        全力を合図から引くので、足りない分より多くは着工しない。"""
        best = 0.0
        for good, qty in recipe["outputs"].items():
            history = demand.get(good, [])
            wanted = max(
                sum(history) / len(history) if history else 0,
                recycling.needed(island, ctx.defs, good),
            )
            pending = EntryExit._opening(
                island, ctx, good, lambda f: recycling.is_yard(ctx.defs, f)
            )
            running = recycling.capacity(island, ctx.defs, good, worn=True)
            fill = EntryExit._queued_fill(
                ctx, good, qty, pending, wanted, running, shortages, prices, cost
            )
            best = max(
                best, min(fill, recycling.room_for(island, ctx.defs, ctx.config, {good: qty}))
            )
        return best

    @staticmethod
    def _with_room(
        island: IslandState, ctx: StageContext, kind: str, recipe: Mapping[str, Any], fill: float
    ) -> float:
        """参入の合図を通さずに足す施設 kind（売り逃しの建て増し・品切れの原料の作り手）の、売れると
        見込む割合 fill。回収業者は、くずの残りで動ける割合（recycling.room_for。FM-88）まで。"""
        if not ctx.defs.facilities[kind].get("urban_mine"):
            return fill
        return min(fill, recycling.room_for(island, ctx.defs, ctx.config, recipe["outputs"]))

    @staticmethod
    def _plant_fill(
        island: IslandState,
        ctx: StageContext,
        kind: str,
        recipe: dict[str, Any],
        shortages: dict[str, list[int]],
        demand: dict[str, list[int]],
        capacity: dict[str, int],
        prices: dict[str, int],
        cost: int,
        spare: dict[str, list[dict[str, int]]] | None = None,
    ) -> float:
        """店のほかの新しい施設 kind が売れると見込む割合: 回収業者は _yard_fill、ほかは _fill。"""
        if ctx.defs.facilities[kind].get("urban_mine"):
            return EntryExit._yard_fill(island, ctx, recipe, shortages, demand, prices, cost)
        if is_recycled(recipe):
            # くずを溶かす作り方（電炉と銅くずの精錬。FM-88）では、使い残しの力（FM-91）を見ない。
            # くずから作るほうが鉱石から作るより安いので、鉱石の作り手に売れ残りがあっても、新しい
            # 施設は売れる。建ちすぎは、続けて集められるくずの空き（recycling.entry_room）が止める
            spare = None
        settings = ctx.config.get("firms")
        return EntryExit._fill(recipe, shortages, demand, capacity, prices, cost, settings, spare)

    @staticmethod
    def _pipeline(island: IslandState, ctx: StageContext, yards: bool = False) -> set[str]:
        """新しい民営工場が建てている途中か、動き出して firms.price_turns ターンたたない財
        （その工場が売り出した後の値段と品切れを見てから、次の参入を決める）。小売りを売る店と
        回収業者は待たせない（工事中と開いて間もない分は _shop_fill・_yard_fill が合図から引く。
        FM-69・FM-88）。yards が真なら回収業者の集めるくずも数える。"""
        recent = ctx.turn - ctx.config.get("firms.price_turns")
        goods: set[str] = set()
        for f in island.facilities:
            if not is_private_site(f) and f.economy.get("entered", -(10**9)) <= recent:
                continue
            if retail.sells_retail(ctx.defs, ctx.config, f):
                continue
            if not yards and recycling.is_yard(ctx.defs, f):
                continue
            goods.update(ctx.defs.facilities[f.kind]["recipes"][f.recipe]["outputs"])
        return goods

    @staticmethod
    def _inputs_short(
        recipe: dict[str, Any], shortages: dict[str, list[int]], settings: dict[str, Any]
    ) -> str | None:
        """直近 firms.price_turns ターンのうち firms.shortage_turns ターン以上、新しい工場の全力の
        使う量の firms.entry_gap 倍以上足りなかった原料（なければ None）。"""
        goods = EntryExit._short_goods(recipe, shortages, settings)
        return goods[0] if goods else None

    @staticmethod
    def _short_goods(
        recipe: dict[str, Any], shortages: dict[str, list[int]], settings: dict[str, Any]
    ) -> list[str]:
        """_inputs_short の決まりで品切れ続きの原料のすべて（名前の順）。"""
        found = []
        for g, qty in sorted(recipe.get("inputs", {}).items()):
            if g in recipe.get("optional_inputs", ()):
                continue  # なくても動く消耗品の品切れでは参入を止めない（FM-67）
            gap = settings["entry_gap"] * qty
            short = sum(1 for amount in shortages.get(g, []) if amount >= gap)
            if short >= settings["shortage_turns"]:
                found.append(g)
        return found

    def _short_makers(
        self,
        island: IslandState,
        ctx: StageContext,
        recipe: dict[str, Any],
        fill: float,
        shortages: dict[str, list[int]],
        supplied: set[str],
        busy: set[str],
    ) -> list[tuple[str, str, float]]:
        """原料が品切れ続きで参入できない工場（作り方 recipe、売れる見込みの割合 fill）のために、
        品切れの原料を作る民営の施設を参入の候補にする（施設, 作り方, 売れる見込みの割合）の一覧。

        原料の工場の売れる見込みは「直近の足りない量の平均 ＋ 新しい工場が使う量（全力の使う量 ×
        fill）」÷ 原料の工場の全力の産出（1まで）。原料の工場は、自分の品切れの合図（足りない量が
        自分の全力の産出の firms.entry_gap 倍）だけを見るので、新しい工場の使う量の entry_gap 倍は
        足りないが原料の工場1つ分には届かない隙間で、下流も上流も建たなかった（2026-11-02 の調べ。
        500 ターンで島×ターンの 2 割余りが inputs_short）。現実では、作りたい会社の注文の見込みが
        原料の会社の増産の決め手になる。作る施設が建っている途中・動き出したばかりの原料と、自分の
        原料も品切れ続きの作り方は候補にしない（品切れを上流へ移すだけなので）。"""
        settings = ctx.config.get("firms")
        found = []
        for good in self._short_goods(recipe, shortages, settings):
            makers = self._makers(island, ctx, [good], supplied, busy)
            if makers is None:
                continue
            mkind, mname = makers[good]
            mrecipe = ctx.defs.facilities[mkind]["recipes"][mname]
            if self._inputs_short(mrecipe, shortages, settings):
                continue
            history = shortages.get(good, [])
            gap = sum(history) / len(history) if history else 0.0
            need = gap + recipe["inputs"][good] * fill
            mfill = min(1.0, need / max(1, mrecipe["outputs"][good]))
            mfill = self._with_room(island, ctx, mkind, mrecipe, mfill)
            if mfill > 0:  # 回収業者は、今の業者でもうくずを集めきれるなら増やさない（FM-88）
                found.append((mkind, mname, mfill))
        return found

    @staticmethod
    def _inputs_capped(
        island: IslandState,
        ctx: StageContext,
        recipe: dict[str, Any],
        capacity: dict[str, int],
        uses: dict[str, int],
        demand: dict[str, list[int]],
        expandable: dict[str, bool],
    ) -> str | None:
        """新しい工場の全力の使う量の firms.entry_gap 倍の空き（今ある施設の全力の産出 − 今ある施設
        の全力の使う量か直近の買いたい量の平均の大きい方）がなく、それを作る施設も島にこれ以上建てら
        れない原料（鉱山の数の上限など。expandable に財ごとの答えをためる。なければ None）。

        島の外から運べない財だけを作る作り方（発電）は、firms.entry_counts_imports が入なら、商社が
        これからも輸入する原料に空きがあると見る（FM-96。輸入をやめて残った荷を売り切るだけの
        原料は除く）。運べる財の工場は、製品のほうを輸入できるので今までどおり島の空きを待つ。"""
        gap = ctx.config.get("firms.entry_gap")
        imported: set[str] = set()
        if ctx.config.get("firms.entry_counts_imports") and not any(
            trade.tradable(ctx.defs, g) for g in recipe.get("outputs", {})
        ):
            imported = trade_traders.imported(island, ctx.config, buying=True)
        for g, qty in sorted(recipe.get("inputs", {}).items()):
            if g in recipe.get("optional_inputs", ()) or g in imported:
                continue
            wanted = demand.get(g, [])
            used = max(uses.get(g, 0), sum(wanted) / len(wanted) if wanted else 0)
            spare = capacity.get(g, 0) - used
            if spare >= gap * qty:
                continue
            if g not in expandable:
                expandable[g] = EntryExit._expandable(island, ctx, g)
            if not expandable[g]:
                return g
        return None

    @staticmethod
    def _expandable(island: IslandState, ctx: StageContext, good: str) -> bool:
        """good を作る施設を、島のどこかに新しく建てられるか（数の上限・地下資源・地形で見る。
        工業団地の指定はプレイヤーが足せるので見ない。回収業者は続けて集められるくずが足りるときだけ。
        FM-88）。"""
        defs = ctx.defs
        occupied = island.facilities_by_tile()
        for kind, fdef in sorted(defs.facilities.items()):
            limit = fac.island_limit(defs, island, kind)
            if limit is not None and sum(1 for f in island.facilities if f.kind == kind) >= limit:
                continue
            for rname, recipe in sorted(fdef["recipes"].items()):
                if good not in recipe.get("outputs", {}):
                    continue
                if not recycling.entry_room(island, defs, ctx.config, kind, rname):
                    continue
                for tile in island.tiles:
                    if (tile.x, tile.y) in occupied:
                        continue
                    problem = fac.placement_problem(defs, island, kind, tile.x, tile.y, rname)
                    if problem is None or problem[0] == "reason_zone_required":
                        return True
        return False

    @staticmethod
    def _coming(island: IslandState, ctx: StageContext) -> set[str]:
        """工事中の施設（民営も国営も）が作る財。原料の工場が建っている途中なら、その原料を使う
        工場も参入してよい（組の参入。回7 後半）。"""
        goods: set[str] = set()
        for f in island.facilities:
            if not f.built and not fac.is_housing(ctx.config, f):
                goods |= set(fac.recipe_of(ctx.defs, f)["outputs"])
        return goods

    @staticmethod
    def _makers(
        island: IslandState,
        ctx: StageContext,
        goods: list[str],
        supplied: set[str],
        busy: set[str],
    ) -> dict[str, tuple[str, str]] | None:
        """島で作られていない原料 goods のそれぞれを、島にある原料だけで作れる民営の施設と作り方
        （組の参入。回7 後半）。1つでも作れない原料があれば None。

        前は原料が島で作られていなければ参入しなかったので、部品工場のない島に自動車工場が建たず、
        自動車工場のない島に部品工場も建たなかった（綿の農場のない島の衣料工場も同じ）。現実でも、
        組み立ての会社が来るときに部品の会社がいっしょに来る（系列の進出）。作り方が複数あれば、
        原料を島で多く作っている作り方（同じなら名前の順）にする。"""
        defs = ctx.defs
        found: dict[str, tuple[str, str]] = {}
        for good in goods:
            if good in busy:
                return None  # 作る工場が建っている途中か、動き出したばかり
            choices = []
            for kind in defs.makers_of(good):
                if not private_allowed(defs, island, kind):
                    continue
                fdef = defs.facilities[kind]
                for rname, recipe in sorted(fdef["recipes"].items()):
                    if is_variant(
                        rname, recipe
                    ):  # 参入は基本の作り方で。電子機器・農場の段階は建ててから
                        continue
                    if good not in recipe["outputs"] or not set(recipe["inputs"]) <= supplied:
                        continue
                    if fac.recipe_problem(defs, island, kind, rname) is not None:
                        continue
                    if not recycling.entry_room(island, defs, ctx.config, kind, rname):
                        continue  # 回収業者と電炉などは続けて集まるくずが足りるときだけ（FM-88）
                    choices.append((-len(recipe["inputs"]), kind, rname))
            if not choices:
                return None
            _, kind, rname = min(choices)
            found[good] = (kind, rname)
        return found

    @staticmethod
    def _import_prices(island: IslandState, ctx: StageContext) -> dict[str, int]:
        """島で作られておらず海外の商人からしか買えない財の、商人の売り値（財 → 値段）。作り方の
        見直しで、原料をこの値段で見る（_costed）。島の値段は、だれも買っていなければ初めの値段の
        ままで安く見えるため、鋼鉄を作っていない国で民営の工場が鋼鉄から作る方式に替え、翌ターン
        「鋼鉄が高く採算が合わない」で止まっていた（試し遊び1回目の報告の決め 1）。

        参入の採算は島の値段のまま見る（建つまでに島で作り始めることが多い。参入にも商人の値段を
        使うと、鋼鉄を作っていない島で機械工場が建たず、海外の商人が来なくなった後に機械が何十
        ターンも島から消え、値段が初めの4倍を超えた。1つの島の 300 ターンの試験）。

        商社が貿易圏から輸入している財は、商人だけから買う財ではないので島の値段で見る。

        この見方で、鋼鉄を作っておらず輸入もしていない島の民営の工場は、鋼鉄を使わない作り方を選ぶ
        （消費財工場なら木材だけの作り方）。標準の計画は鋼鉄を欲しがる施設を見て製鉄所を建てるので、
        その世界では製鉄所と自動車の工場が前より少なく建ち、quick の 300 ターンで自動車の買い物が
        3 分の 1 ほどになった（この見方をやめると戻る。2026-10-20 の測り）。"""
        made = EntryExit._made(island, ctx)
        bought = trade_traders.imported(island, ctx.config)
        offers = merchant.offers(island, ctx.defs, ctx.config, ctx.turn)
        return {good: price for good, _, price in offers if good not in made | bought}

    @staticmethod
    def _costed(
        prices: dict[str, int], imports: dict[str, int], recipe: dict[str, Any]
    ) -> dict[str, int]:
        """作り方 recipe の採算に使う値段: 原料のうち商人からしか買えない財だけ、商人の売り値まで
        上げる。作る物の値段は上げない（作る物まで上げると、島で作っていない物がみな商人の値段で
        売れると見え、綿の工場と農場が早く建って綿が余り、値段が初めの 0.1% まで下がった）。"""
        out = dict(prices)
        for good in recipe.get("inputs", {}):
            if good in imports:
                out[good] = max(out.get(good, 0), imports[good])
        return out

    @staticmethod
    def _made(island: IslandState, ctx: StageContext) -> set[str]:
        """動いている施設が作っている財。"""
        goods: set[str] = set()
        for f in island.facilities:
            if f.built and not is_shut(f):
                goods |= set(ctx.defs.facilities[f.kind]["recipes"][f.recipe].get("outputs", {}))
        return goods

    def _works_supplied(self, island: IslandState, ctx: StageContext, f: Facility) -> bool:
        """施設 f の建て増しの工事の資材が、どれも島で作られているか、直近に売りに出ていたか
        （工場の建て増しと同じ見方。W-308）。"""
        on_sale = {g for g, h in island.economy.finance.get("supply", {}).items() if any(h)}
        materials = ctx.defs.facilities[f.kind]["construction"].get("materials", {})
        return not set(materials) - self._supplied(island, ctx) - on_sale

    @staticmethod
    def _supplied(island: IslandState, ctx: StageContext) -> set[str]:
        """島で手に入る財: 動いている施設が作っている財（国の倉庫の物は、政府が売りに出さなければ
        市場に出ないので数えない）と、商社が輸入している財・海外の商人が売っている財（フェーズ3-1）。

        海外の商人の財は、商人が持ってくる量を減らし始める（foreign_merchant.taper_from。FX-27）
        までだけ数える。減らし始めた後は、商人の財だけを頼りに新しい工場を建てない（去っていく
        ただ1つの売り手の原料で製油所を建て、商人が去ると動けずに残った。2026-11-02、#247 の
        門の試験）。現実でも、ただ1つの輸入元が引き上げると分かっている原料に新しい工場は建てない。"""
        goods = EntryExit._made(island, ctx)
        goods |= trade_traders.imported(island, ctx.config)
        if merchant.taper(island, ctx.config, ctx.turn) >= 1:
            goods |= {g for g, _, _ in merchant.offers(island, ctx.defs, ctx.config, ctx.turn)}
        return goods

    @staticmethod
    def _threshold(island: IslandState, ctx: StageContext) -> float:
        """参入に要る利益率: 借りる金利（建設費の7割を借りたとき）+ firms.entry_margin（体制の特色
        entry_margin があればそちら。市場経済。フェーズ3-4）。"""
        return banks.entry_rate(island, ctx.defs, ctx.config)

    def _place(
        self,
        island: IslandState,
        ctx: StageContext,
        kind: str,
        rname: str,
        capital: int,
        portion: int,
        prices: dict[str, int],
        wage: int,
        goods: set[str],
    ) -> Placed | tuple[str, dict[str, Any]]:
        """新しい施設を建てる場所（_site）と、その場所で要る建設費。建てられなければ、そのわけと
        引数。capital は場所によらない建設費（小さく建てるならその大きさの分）、goods は島で手に入る
        財。"""
        defs, config = ctx.defs, ctx.config
        site = self._site(island, ctx, kind, rname, portion, goods)
        if isinstance(site, str):
            return site, {}
        pos, freight = site
        if needs_site_work(island, defs, config, kind, pos):
            # 空き地に造成して建てる（FM-61）: 造成の資材が手に入り、造成の費用を足した建設費で
            # 見込みの利益率が要る利益率を超えるか
            works = config.get("firms.site_work")["materials"]
            unavailable = sorted(set(works) - goods)
            if unavailable:
                return "materials", {"goods": unavailable}
            # 小さく建てる（FM-85）なら、造成もその大きさの分
            works_cost = site_cost(defs, config, kind, prices, wage)
            capital += round_money(fac.by_part(works_cost, portion))
        # 発電所のある送電網から離れたマスなら、引き込みの送電線を自分で引く（FM-84）。線は
        # 小さく建てる工場（FM-85）も全部の長さなので、大きさで割らずに足す
        hookup = grid_hookup(island, ctx, kind, rname, pos, goods)
        if isinstance(hookup, tuple):
            return hookup
        if hookup is not None:
            capital += round_money(hookup_cost(hookup, prices, wage))
        return Placed(pos, freight, capital, hookup)

    def _site(
        self,
        island: IslandState,
        ctx: StageContext,
        kind: str,
        rname: str,
        portion: int = fac.FULL,
        goods: set[str] | None = None,
    ) -> tuple[tuple[int, int], int] | str:
        """建てる場所: 空いた工業団地のマスのうち、通勤圏の失業者と商業・サービス業の店で働く人
        （ほかの施設は店から引き抜ける。回4）が要る人数の半分以上いて、見込みの利益率が最も高いマス
        （FM-100。firms.site_by_return が切なら、運賃の率が最も低いマス）。なければ、そのわけ
        （no_zone: 地形の合う空いた工業団地のマスがない、no_workers: あるが通勤圏に雇える人が
        足りない）。

        農場と漁港（firms.open_land）は、工業団地のほかに、指定のない人の住んでいないマスにも建つ
        （回6。現実の開墾は国が土地の用途を決めるのを待たない。命令を出さない国では工業団地が
        埋まると魚が何倍に値上がりしても漁港が建たず、人が増えて飢饉になった）。オフィス街に建つ施設は
        _office_site（わけは no_office と no_office_workers）。

        ほかの工場も、空いた工業団地のマスにも建て増しの場所にも建てられなければ、指定のない人の
        住んでいないマスに建つ（FM-61。2026-11-10）。そのマスでは造成の費用（firms.site_work）を
        足す（needs_site_work）。前は工業団地を指定しない国で建材工場と食品工場が建たず、木材や
        穀物が増えてもその先が作られなかった（X870 の quick で島×ターン 5,436 と 1,387）。

        portion は小さく建てるとき（FM-85）の大きさ（全力の 1 つ分に対する 1000 分の 1）。要る人数は
        その大きさの分で、ほかの施設の建て増しの場所には建てない（小さな新しい工場として建つ）。

        firms.site_by_return が入なら、運賃の率でなく見込みの利益率が一番高いマス（_best_spot。
        FM-100）。goods（島で作られているか売りに出ている財）は、そのときに引き込みの送電線の資材が
        そろうマスかを見るのに使う。"""
        defs, config = ctx.defs, ctx.config
        need = fac.by_part(fac.workers_needed(defs, kind), portion)
        radius = fac.commute_radius(defs, config, kind)
        shop = services.staff_by_tile(island, config)
        occupied = island.facilities_by_tile()
        open_land = kind in config.get("firms.open_land")
        dark = False  # 枠の空いた町がどれも発電所のある送電網につながっていない（FM-84）
        is_shop = retail.is_shop(defs, kind)
        if is_shop:  # 町の中の店（回7）: 枠の空いた町のマス
            occupied = {}
            towns = {pos for pos, _ in retail.free_towns(island, defs, config)}
            power = config.get("power.good")
            uses_power = defs.facilities[kind]["recipes"][rname].get("inputs", {}).get(power)
            if towns and uses_power and config.get("firms.grid_hookup"):
                # 店は町の送電網の電力で動く。町へ送電線を引くのは店ではないので、発電所のある
                # 送電網につながった町にだけ入る（FM-84。前は送電網のない町に入り、一度も動かずに
                # 閉じた）
                towns &= powered_tiles(island, defs, power)
                dark = not towns
        zone = defs.facilities[kind].get("zone") or ZONE_INDUSTRIAL
        if zone == ZONE_OFFICE:
            return self._office_site(island, ctx, kind, rname, need)
        spots = []
        fitting = 0
        for tile in island.tiles:
            if is_shop:
                if (tile.x, tile.y) not in towns:
                    continue
            elif (tile.x, tile.y) in occupied:
                continue
            elif tile.zone != zone and not (open_land and _open_tile(tile)):
                continue
            if fac.placement_problem(defs, island, kind, tile.x, tile.y, rname) is not None:
                continue
            fitting += 1
            if self._idle_near(island, defs, (tile.x, tile.y), radius, shop) * 2 >= need:
                spots.append((tile.x, tile.y))
        if not spots and not is_shop and portion == fac.FULL:
            # 空いたマスがなければ、同じ作り方の民営の同じ施設を建て増す（段6 A3）
            spots = self._expansion_spots(island, ctx, kind, rname, need, radius, shop)
        industrial = zone == ZONE_INDUSTRIAL and not open_land
        if not spots and industrial and not is_shop:
            # それもなければ、工業団地の外の指定のない人の住んでいないマスに造成して建つ（FM-61）
            for tile in island.tiles:
                if (tile.x, tile.y) in occupied or not _open_tile(tile):
                    continue
                if fac.placement_problem(defs, island, kind, tile.x, tile.y, rname) is not None:
                    continue
                fitting += 1
                if self._idle_near(island, defs, (tile.x, tile.y), radius, shop) * 2 >= need:
                    spots.append((tile.x, tile.y))
        if not spots:
            if fitting:
                return "no_workers"
            if dark:
                return "no_grid_town"  # 枠の空いた町に電気が来ていない（FM-84）
            if is_shop:
                return "no_town"  # 店の枠の空いた町がない（回7）
            return "no_commercial" if zone == ZONE_COMMERCIAL else "no_zone"
        if is_shop:  # 運賃は見ない（マスを取らない）。人の多い町から
            best = max(spots, key=lambda p: (island.tile(*p).population, -p[1], -p[0]))
            return best, 0
        rates = freight_rates.candidate_rates(island, defs, config, kind, rname, spots)
        if config.get("firms.site_by_return"):
            best = self._best_spot(island, ctx, kind, rname, rates, portion, goods)
        else:
            best = min(spots, key=lambda p: (rates[p], p[1], p[0]))
        return best, rates[best]

    @staticmethod
    def _best_spot(
        island: IslandState,
        ctx: StageContext,
        kind: str,
        rname: str,
        rates: dict[tuple[int, int], int],
        portion: int,
        goods: set[str] | None = None,
    ) -> tuple[int, int]:
        """建てられるマス（rates: マス → 運賃の率）のうち、そこに建てたときの見込みの年の利益率
        （entry_return）が一番高いマス（FM-100）。場所で変わるのは、生産性（道路・肥沃度・汚染・水・
        近くの同じ産業）と運賃と、造成（FM-61）と引き込みの送電線（FM-84）の費用。どのマスでも赤字
        なら（値段の探り entry_price や、組の原料の工場）、要る利益率 × 建設費に足りない額が一番
        小さいマス。同じ見込みなら運賃の安い順、上と左のマスから。

        線をつなげないマスと、線の資材が goods にそろわないマスは選ばない。そういうマスだけなら
        運賃の一番安いマスを返す（わけは呼ぶ側の grid_hookup が残す）。設備投資補助は場所で
        変わらないので入れない（値段の探り entry_price と同じ場所を選ぶ）。"""
        defs, config = ctx.defs, ctx.config
        prices = average_prices(island, config.get("firms.price_turns"))
        wage = island.economy.average_wage
        plain = round_money(construction_cost(defs, kind, prices, wage))
        works = round_money(site_cost(defs, config, kind, prices, wage))
        recipe = defs.facilities[kind]["recipes"][rname]
        lines = EntryExit._line_lengths(island, ctx, kind, rname)
        # 生産性と、造成のいる・いらないと、引く線の長さが同じマスどうしは、運賃の一番安いマスだけを
        # 見ればよい
        groups: dict[tuple[int, bool, int], tuple[int, int, int]] = {}
        for (x, y), rate in rates.items():
            n = 0
            if lines is not None and fac.expansion_target(island, kind, x, y) is None:
                n = lines.get((x, y), -1)
                if n < 0:
                    continue  # 発電所のある送電網へつなげないマス
            value = productivity.productivity(island, defs, config, recipe, x, y)
            key = (value, needs_site_work(island, defs, config, kind, (x, y)), n)
            spot = (rate, y, x)
            if key not in groups or spot < groups[key]:
                groups[key] = spot
        best = []
        for (_, clearing, n), (rate, y, x) in groups.items():
            capital = plain + (works if clearing else 0)
            if n:
                # 長さは _line_lengths で分かっている。差し替えた式が途中で送電網を
                # 変え得るときだけ、これまでどおり経路を探し直す。
                if ctx.formulas.get("entry_return") is entry_return:
                    line = _line_work(defs, n, goods)
                else:
                    line = grid_hookup(island, ctx, kind, rname, (x, y), goods)
                if isinstance(line, tuple):
                    continue  # 線の資材がそろわない
                cost = round_money(hookup_cost(line, prices, wage))
                capital += round_money(full_equivalent(cost, portion))
            r = ctx.formula("entry_return")(island, ctx, kind, rname, prices, rate, capital, (x, y))
            best.append((r, capital, rate, y, x))
        if not best:
            return min(rates, key=lambda p: (rates[p], p[1], p[0]))
        if max(best)[0] > 0:
            *_, y, x = min((-r, rate, y, x) for r, _, rate, y, x in best)
            return x, y
        # どのマスでも赤字: 率（利益 ÷ 建設費）で比べると、送電線や造成で建設費のかさむマスほど率が
        # 0 に近く見えて選ばれる。要る利益（要る利益率 × 建設費）に足りない額の小さい順に見る
        need = EntryExit._threshold(island, ctx)
        if need == float("inf"):  # 銀行がなく参入できない島: 赤字の小さい順、建設費の安い順
            *_, y, x = min((-r * cost, cost, rate, y, x) for r, cost, rate, y, x in best)
        else:
            *_, y, x = min(((need - r) * cost, rate, y, x) for r, cost, rate, y, x in best)
        return x, y

    @staticmethod
    def _line_lengths(
        island: IslandState, ctx: StageContext, kind: str, rname: str
    ) -> dict[tuple[int, int], int] | None:
        """引き込みの送電線（FM-84）が要る作り方なら、マスごとの新しく引くマスの数。要らなければ
        None。"""
        config = ctx.config
        inputs = ctx.defs.facilities[kind]["recipes"][rname].get("inputs", {})
        if not config.get("firms.grid_hookup") or not inputs.get(config.get("power.good")):
            return None
        return hookup_lengths(island, ctx.defs, config)

    def _office_site(
        self, island: IslandState, ctx: StageContext, kind: str, rname: str, need: int
    ) -> tuple[tuple[int, int], int] | str:
        """オフィス街に新しく建つ民営の施設（企業向けサービスの事業所。設計書 17 PS-05）の場所:
        空いたオフィス街、なければ用途の決まっていない人の住んでいない空き地（建てるときに _build が
        オフィス街にする）。どちらも首都に近い順。建てられるマスかと、通勤圏に雇える人が要る人数
        need の半分以上いるかは、ほかの施設と同じに見る。今ある事業所の建て増しは _invest が先に
        見る。"""
        defs = ctx.defs
        radius = fac.commute_radius(defs, ctx.config, kind)
        shop = services.staff_by_tile(island, ctx.config)
        occupied = island.facilities_by_tile()
        center = island.capital or (island.size // 2, island.size // 2)
        near = [p for p in within(island, center, island.size) if p not in occupied]
        zoned = [p for p in near if island.tile(*p).zone == ZONE_OFFICE]
        empty = [p for p in near if _open_tile(island.tile(*p))]
        fitting = False
        for pos in (*zoned, *empty):
            if fac.placement_problem(defs, island, kind, *pos, rname, rezone=True) is not None:
                continue
            fitting = True
            if self._idle_near(island, defs, pos, radius, shop) * 2 >= need:
                return pos, 0
        return "no_office_workers" if fitting else "no_office"

    @staticmethod
    def _idle_near(
        island: IslandState,
        defs: Defs,
        pos: tuple[int, int],
        radius: int,
        shop: dict[tuple[int, int], int],
    ) -> int:
        """pos の通勤圏で雇える人（失業者と、商業・サービス業の店で働く人。回4）。"""
        idle = 0
        for x, y in within(island, pos, radius):
            t = island.tile(x, y)
            if t.population:
                idle += max(0, fac.labor_force(defs, island, t) - t.ext.get("employed", 0))
                idle += shop.get((x, y), 0)
        return idle

    @staticmethod
    def _expansion_spots(
        island: IslandState,
        ctx: StageContext,
        kind: str,
        rname: str,
        need: int,
        radius: int,
        shop: dict[tuple[int, int], int],
    ) -> list[tuple[int, int]]:
        """建て増せる民営の同じ施設のマス（同じ作り方、規模に空きがあり、閉じかけでも差し押さえ
        中でもない。通勤圏に雇える人が要る人数の半分以上いる）。"""
        defs = ctx.defs
        limit = fac.max_size(defs, kind)
        spots = []
        for f in island.facilities:
            if f.kind != kind or f.recipe != rname or f.owner != OWNER_PRIVATE or not f.built:
                continue
            if "closing" in f.economy or "foreclosed" in f.economy or not fac.on_map(f):
                continue
            if fac.PART in f.ext:
                continue  # 小さく建てた施設（FM-85）は、自分の売れ行きで大きくなる（_invest）
            if fac.size_of(f) + fac.pending_expansions(island, f) >= limit:
                continue
            if EntryExit._idle_near(island, defs, (f.x, f.y), radius, shop) * 2 >= need:
                spots.append((f.x, f.y))
        return spots

    def _finance(
        self,
        island: IslandState,
        ctx: StageContext,
        amount: int,
        earnings: int,
        kind: str = "",
        target: Facility | None = None,
        exclude: int | None = None,
        prefer: int | None = None,
        buyout: bool = False,
        price_earnings: int | None = None,
    ) -> list[tuple[str, int, int]] | tuple[str, dict[str, Any]]:
        """出資と建設資金の融資の組み立て: [(銀行, 借りる額, 金利)]（出資は amount − 借りる額の合
        計）。資産を持つ層が出資しきれないか、審査に通らなければ、そのわけ（わけと引数の組）。
        国債の債務不履行で損をして新しい融資を止めている銀行からは借りない。

        建て増し（target）は、融資が済んだ後に建て増す施設へ移るので、大口融資の上限はその施設への
        今の残高を足して見て（exposure_room）、返済の余裕もその施設の今の返済と利益を足して見る
        （W-186 回3）。

        exclude は出資させない企業の番号（居抜きの売りで、売りに出した施設の元の企業。FM-60）。
        prefer は先に出資させる企業の番号（組で建てた原料の工場の企業。FM-72）。buyout は居抜きの
        買い取り（公募増資と、資本家階級が株を売って出資に充てる道は、新しい施設だけ。設計書 16
        SM-15・16）。"""
        config = ctx.config
        fresh = bool(kind) and target is None and not buyout  # 新しい施設を建てる出資
        island.scratch.pop(ENTRY_PLEDGE, None)
        island.scratch.pop(ENTRY_POOL, None)
        want = amount - round_money(amount * config.get("firms.equity_share"))
        if OWNERS not in island.economy.households:
            return ("no_owners", {})
        offers = []
        stopped = []  # 新しい融資を止めている銀行が、止めるのをやめるターン
        for bank in banks.active_banks(island):
            if banks.labor_ratio(island, config, ctx.defs, bank) <= 0:
                continue
            if banks.lending_stopped(island, bank, ctx.turn):
                stopped.append(banks.facility_of(island, bank).economy["crunch_until"])
                continue
            offers.append((banks.margin_of(island, config, bank), bank))
        pieces = []
        left = want
        for _, bank in sorted(offers):
            if target is None:
                limit = banks.exposure_limit(island, config, bank, ctx.turn)
            else:
                borrower = facility_entity(target.id)
                limit = banks.exposure_room(island, config, bank, borrower, ctx.turn)
            room = min(banks.capital_room(island, config, bank, ctx.turn), limit)
            piece = min(left, room)
            if piece > 0:
                pieces.append((bank, piece))
                left -= piece
        capacity = want - left  # 実績のある会社が借りられる額
        # 創業融資（2026-11-03）: 実績のない会社は建設費の (1 − firms.startup_equity_share) まで
        startup = min(
            capacity, amount - round_money(amount * config.get("firms.startup_equity_share"))
        )

        def loan_for(number: int | None) -> int:
            if number is not None and companies.established(island, config, number, ctx.turn):
                return capacity
            return startup

        # 資本家階級は暮らしの分（次のターンの消費の見込みと食べ物の額）を残した預金から出す
        have = owners_spare(island, ctx.defs, config)
        pledge_plan: list[tuple[str, int, int]] = []
        investor: tuple[str, int | None] | None = None
        if target is not None:  # 建て増し: 出資するのは建て増す施設の持ち主（手元は _build で見る）
            number = companies.private_firm_of(island, target)
            loan = capacity if number is None else loan_for(number)
            have = max(have, amount - loan)
        elif kind:
            # 出資するのは、お金のある企業か、新しい企業を起こす資本家階級（回7。
            # economy/companies.py）。資本家階級の預金で足りなければ、持っている会社の株を担保に
            # 借りて足す（2026-11-03）
            keep = 0  # 株を担保に借りたあと、資本家階級の手元に残す返済の分

            def pledge_room() -> int:
                nonlocal keep
                pledge_plan[:] = self._pledge_plan(island, ctx, offers, self._trim(pieces, startup))
                keep = self._pledge_keep(island, ctx, amount - startup, pledge_plan)
                return sum(p for _, p, _ in pledge_plan) - keep

            investor = companies.choose_investor(
                island,
                ctx.defs,
                kind,
                lambda n: amount - loan_for(n),
                pledge_room,
                exclude,
                prefer=prefer,
                config=config,
            )
            loan = startup if investor is None else loan_for(investor[1])
            if investor is not None:
                if investor[1] is None and have < amount - loan:
                    pledge_plan = self._trim(pledge_plan, amount - loan - have + keep)
                else:
                    pledge_plan = []
                have = max(have, amount - loan)
        else:  # 出資する者を選ばない呼び方（試験）: 実績のある会社と同じに借りる
            loan = capacity
        pool: list[tuple[int, int]] = []
        if kind and target is None and investor is None and have < amount - loan:
            # 公募増資（設計書 16 SM-15・16）: 1 社でも資本家階級でも出せないとき、上場企業（と上場
            # できる企業）が新しい株を売って集める。予告だけして、この月は建てない（売り出すのは
            # 次の月の段 stocks。集まれば、その月の参入でその企業が出す）。共同出資より先に試す。
            # 居抜きの買い取りには使わない（新しい施設だけ）
            announced = None
            if fresh:
                announced = self._announce_offering(
                    island, ctx, kind, amount, earnings, loan_for, pieces, exclude
                )
            if announced is not None:
                island.scratch["entry_investor"] = None
                return ("offering_announced", announced)
            # 共同出資（FM-77）: 1 社でも資本家階級でも出せないとき、資本家階級が持つ会社の手元から
            # 引き出し合わせて新しい会社を起こす
            pool = self._pool_plan(island, ctx, kind, amount - loan - have, exclude)
            if pool:
                investor = (household(OWNERS), None)
                pledge_plan = []
                have = amount - loan
        island.scratch["entry_investor"] = investor
        pieces = self._trim(pieces, loan)
        if have < amount - loan:
            if stopped and loan == 0:
                return ("credit_crunch", {"turn": min(stopped) - 1})
            pledged = sum(p for _, p, _ in pledge_plan)
            args = {"need": amount - loan, "have": have, "loan": loan, "pledge": pledged}
            if fresh:
                # 資本家階級は、足りない分の上場株を次の月に売りに出す（設計書 16 SM-16）
                stocks.note_owners_raise(island, config, amount - loan - have, ctx.turn)
            return ("owners_short", args)
        turns = config.get("loans.construction_turns")
        leverage = to_basis(config.get("banking.rho")) * loan // max(1, amount)
        plan = []
        service = 0
        for bank, piece in pieces:
            rate = island.policy.policy_rate + banks.margin_of(island, config, bank) + leverage
            plan.append((bank, piece, rate))
            service += ledger.interest(piece, rate) + -(-piece // turns)
        if target is not None:
            service += banks.debt_service(island, facility_entity(target.id), ctx.turn)
        coverage = config.get("loans.coverage")
        if earnings < coverage * service:  # 何倍の余裕が要るかも書く（試し遊びで分からなかった）
            args = {"earnings": earnings, "service": service, "coverage": coverage}
            return ("loan_short_of_coverage", args)
        # 値下がりの審査（BK-60）は、いつもの審査に通った段階工事だけにする（断った数が、値下がりを
        # 見込んだために増えた分になる）。新しい参入や建て増しへ広げる時は、画面に出るわけの文
        # entry_block_loan_short_when_cheap を足す
        if service > 0 and price_earnings is not None and price_earnings < service:
            key = "firms.grade_price_refused"
            island.stats[key] = island.stats.get(key, 0) + 1
            return (
                "loan_short_when_cheap",
                {"earnings": price_earnings, "service": service, "coverage": 1},
            )
        island.scratch[ENTRY_PLEDGE] = pledge_plan
        island.scratch[ENTRY_POOL] = pool
        return plan

    def _trader_loans(
        self, island: IslandState, ctx: StageContext, f: Facility, amount: int, earnings: int
    ) -> list[tuple[str, int, int]] | None:
        """商社 f の建て増し（W-308）の建設資金の融資の組み立て: [(銀行, 額, 金利)]。
        工場の建て増しと同じ審査（_finance）に通らなければ None。"""
        plan = self._finance(island, ctx, amount, earnings, f.kind, f)
        for key in ("entry_investor", ENTRY_PLEDGE, ENTRY_POOL):  # 参入の途中の控えを残さない
            island.scratch.pop(key, None)
        return plan if isinstance(plan, list) else None

    def _announce_offering(
        self,
        island: IslandState,
        ctx: StageContext,
        kind: str,
        amount: int,
        earnings: int,
        loan_for: Callable[[int | None], int],
        pieces: list[tuple[str, int]],
        exclude: int | None,
    ) -> dict[str, Any] | None:
        """公募増資の予告（設計書 16 SM-15）。予告したら、わけの引数（企業の名前と集める額）を返す。
        切り替え stocks.enabled が切・取引所のない島・公募できる企業がないときは None（何も
        しない）。

        その企業が出すときの融資（loan_for）で返済の余裕の審査（loans.coverage）に通ることと、出資の
        見込みの利益率（(年の変動費の利益 − 設備の年の傷み − 融資の年の利子) × (1 − 法人税率) ÷
        出資）が今の株の利益利回りを上回ることを確かめる。"""
        config = ctx.config
        if not stocks.enabled(config):
            return None
        turns = config.get("loans.construction_turns")
        coverage = config.get("loans.coverage")
        tax = island.policy.corporate_tax / BASIS
        worn = equipment.yearly_wear(ctx.defs, config, kind, island.economy.prices)

        def terms(number: int) -> tuple[int, int, int]:
            """(融資の額, 1 ターンの返済, 1 ターンの利子)"""
            loan = loan_for(number)
            leverage = to_basis(config.get("banking.rho")) * loan // max(1, amount)
            service = interest = 0
            for bank, piece in self._trim(pieces, loan):
                rate = island.policy.policy_rate + banks.margin_of(island, config, bank) + leverage
                interest += ledger.interest(piece, rate)
                service += ledger.interest(piece, rate) + -(-piece // turns)
            return loan, service, interest

        def expected(number: int) -> float:
            loan, service, interest = terms(number)
            if earnings < coverage * service or amount - loan <= 0:
                return -1.0  # 融資の審査に通らない
            return (YEAR * (earnings - interest) - worn) * (1 - tax) / (amount - loan)

        found = stocks.offering_plan(
            island,
            ctx.defs,
            config,
            ctx.turn,
            kind,
            lambda number: amount - loan_for(number),
            expected,
            exclude,
        )
        if found is None:
            return None
        number, raise_ = found
        stocks.announce_offering(island, number, raise_, kind, ctx.turn)
        name = companies.display_name(island, ctx.defs, number)
        island.log.append(
            LogEntry("stock_offering_announced", {"firm": name, "amount": raise_, "facility": kind})
        )
        return {"firm": name, "amount": raise_}

    @staticmethod
    def _pool_plan(
        island: IslandState, ctx: StageContext, kind: str, short: int, exclude: int | None
    ) -> list[tuple[int, int]]:
        """共同出資の組み立て（FM-77。firms.pool_equity）: 新しい施設 kind の出資の足りない分
        short を、資本家階級が持つ民営の企業の手元（companies.spare）の share の割合までから、
        つながる業種の順（同じ種類の施設を持つ・売り先・原料・ほか。companies.choose_investor と
        同じ）・手元の多い順に出し合う。合わせても足りなければ空（出し合わない）。

        建国から 2〜3 年は、資本家階級の預金は暮らしの分で尽き、1 社の手元も工場 1 つの出資に
        届かないので、見込みの黒字の工場が「出資する人のお金が足りない」で建たなかった（ChatGPT
        の Steam 版 36 か月の試しの No.20・28、命令なし 8 島で 6 か月に 6〜28 回）。島の企業の
        手元を合わせれば足りる島が多い。民営の企業はみな資本家階級の持ち物なので、会社から資本家階級へ資本を戻し
        （減資）、資本家階級が新しい会社を起こすのと同じ（持ち株会社が子会社の余ったお金を集めて
        新しい事業を起こす。現実の合弁・グループの出資）。"""
        spec = ctx.config.get("firms.pool_equity")
        if not spec.get("enabled") or short <= 0:
            return []
        if OWNERS not in island.economy.households:
            return []
        config = ctx.config
        direct = stocks.enabled(config) and companies.eligible_kind(ctx.defs, config, kind)
        rows = []
        for key, rec in island.economy.firms.items():
            if rec[companies.OWNER] != OWNER_PRIVATE:
                continue
            number = int(key)
            if number == exclude:
                continue
            # 資本家階級へ資本を戻す形は、株主が資本家階級だけの企業どうしに限る。ほかの株主が
            # いる企業（上場企業など）は、出した企業が新しい企業の株を持つ（SM-17。株式市場が入の
            # ときだけ。_draw_pool）
            if shares.sole_holder(island, number) != household(OWNERS) and not direct:
                continue
            kinds = {f.kind for f in companies.members(island, number)}
            if not kinds:
                continue
            give = int(companies.spare(island, number) * spec["share"])
            if give <= 0:
                continue
            rank = 0 if kind in kinds else companies.relation(ctx.defs, kinds, kind)
            rows.append((rank, -give, number, give))
        plan = []
        for _, _, number, give in sorted(rows):
            take = min(give, short)
            plan.append((number, take))
            short -= take
            if short <= 0:
                return plan
        return []

    @staticmethod
    def _draw_pool(island: IslandState, target: str | None = None) -> int:
        """_pool_plan の組み立てどおり、会社から資本家階級へ資本を戻す（FM-77）。出資の持ち物は、
        会社の手元を戻した割合だけ消す（減資。手元の半分までなので会社の株は残る）。

        株主が資本家階級だけでない会社（上場企業など）は、資本家階級へ戻さず、新しい施設 target に
        じかに出資する（出した会社が新しい企業の株を持つ。設計書 16 SM-17）。じかに出資した額の
        合計を返す（資本家階級が出す額から引く）。"""
        plan = island.scratch.pop(ENTRY_POOL, None) or []
        holder = household(OWNERS)
        total = 0
        direct = 0
        for number, amount in plan:
            name = companies.entity(number)
            cash = ledger.money(island, name)
            amount = min(amount, companies.spare(island, number))
            if amount <= 0 or cash <= 0:
                continue
            if shares.sole_holder(island, number) != holder:
                if target is None:
                    continue
                invest(island, name, target, amount)
                direct += amount
                total += amount
                continue
            ledger.pay(island, name, holder, amount, "equity_return")
            held = ledger.balance(island, ledger.account(holder, ledger.EQUITY, name))
            back = held * amount // cash  # 手元を戻した割合だけ出資の持ち物を消す（会社は残る）
            if back > 0:
                ledger.cancel(island, holder, ledger.EQUITY, name, back, "equity_return")
            total += amount
        if total:
            stats = island.stats
            stats["firms.pooled"] = stats.get("firms.pooled", 0) + total
        return direct

    @staticmethod
    def _join_pooled(island: IslandState, ctx: StageContext, f: Facility, direct: int) -> None:
        """ほかの会社がじかに出資した新しい施設は、その場で新しい企業に入れる（出した会社と
        資本家階級が、出した額の割合で新しい企業の株を持つ。SM-17）。"""
        if direct <= 0 or companies.firm_of(f) is not None:
            return
        if companies.eligible_kind(ctx.defs, ctx.config, f.kind):  # 企業に入らない種類は入れない
            number = companies.new_firm(island, OWNER_PRIVATE, ctx.turn)
            companies.join(island, f, number, ctx.config.get("stocks.par"))

    @staticmethod
    def _borrow_on_shares(island: IslandState, ctx: StageContext, payer: str) -> None:
        """_finance の組み立てどおり、資本家階級が株を担保に銀行から借りる（出資の足りない分）。"""
        plan = island.scratch.pop(ENTRY_PLEDGE, None) or []
        if payer != household(OWNERS):
            return
        turns = ctx.config.get("firms.pledge_turns")
        for bank, piece, rate in plan:
            banks.lend(island, bank, payer, piece, banks.PLEDGE, turns, ctx.turn, rate)
            stats = island.stats
            stats["loans.pledge_new"] = stats.get("loans.pledge_new", 0) + piece

    @staticmethod
    def _pledge_keep(
        island: IslandState, ctx: StageContext, equity: int, plan: list[tuple[str, int, int]]
    ) -> int:
        """株を担保に借りて出資したあと、資本家階級が手元に残す額: 株を担保にした借入の返済（今の
        借入と、出資 equity を全部借りたときの新しい借入の利子と元金）の firms.operating_turns
        ターン分。配当は銀行の段より後に入るので、預金を全部出資に入れると次の月の返済が遅れる。"""
        config = ctx.config
        borrower = household(OWNERS)
        service = sum(
            ledger.interest(banks.outstanding(island, x), x.rate)
            + min(banks.outstanding(island, x), x.installment)
            for x in banks.loans_by_borrower(island, borrower)
            if x.purpose == banks.PLEDGE
        )
        rate = max((r for _, _, r in plan), default=island.policy.policy_rate)
        service += ledger.interest(equity, rate) + -(-equity // config.get("firms.pledge_turns"))
        return service * config.get("firms.operating_turns")

    @staticmethod
    def _trim(pieces: list[Any], total: int) -> list[Any]:
        """銀行ごとの借りる額の並び（(銀行, 額, ...)）を、前から合計 total までに切る。"""
        out = []
        for piece in pieces:
            if total <= 0:
                break
            take = min(piece[1], total)
            out.append((piece[0], take, *piece[2:]))
            total -= take
        return out

    @staticmethod
    def _pledge_plan(
        island: IslandState,
        ctx: StageContext,
        offers: list[tuple[int, str]],
        pieces: list[tuple[str, int]],
    ) -> list[tuple[str, int, int]]:
        """資本家階級が株を担保に借りられる額の組み立て: [(銀行, 額, 金利)]（2026-11-03）。

        担保は資本家階級が持つ民営の企業の株の値打ち（companies.owners_collateral）で、借りられる
        のはその firms.pledge_ratio（掛け目）から、今の株を担保にした借入の残高を引いた分まで。
        金利の低い銀行から順に、この参入の建設資金（pieces）を貸した後の自己資本比率の規制の残り
        と、資本家階級への大口融資の規制の残りの分ずつ借りる。"""
        config = ctx.config
        borrower = household(OWNERS)
        held = sum(
            banks.outstanding(island, x)
            for x in banks.loans_by_borrower(island, borrower)
            if x.purpose == banks.PLEDGE
        )
        # 担保の上場株は時価で数える（設計書 16 SM-20）
        cover = int(
            companies.owners_collateral(island, stocks.enabled(config))
            * config.get("firms.pledge_ratio")
        )
        left = cover - held
        used = dict(pieces)
        rate_of = ctx.formula("loan_rate")
        plan = []
        for _, bank in sorted(offers):
            if left <= 0:
                break
            room = banks.capital_room(island, config, bank, ctx.turn) - used.get(bank, 0)
            room = min(room, banks.exposure_room(island, config, bank, borrower, ctx.turn))
            piece = min(left, room)
            if piece > 0:
                plan.append((bank, piece, rate_of(island, ctx, bank, borrower)))
                left -= piece
        return plan

    def _build(
        self,
        island: IslandState,
        ctx: StageContext,
        kind: str,
        rname: str,
        pos: tuple[int, int],
        capital: int,
        prices: dict[str, int],
        rate: int,
        subsidy: tuple[int, int] = (0, 0),
        grade: tuple[int, int] | None = None,
        prefer: int | None = None,
        earnings: int | None = None,
        portion: int = fac.FULL,
        hookup: dict[str, Any] | None = None,
        grade_part: int | None = None,
        price_earnings: int | None = None,
    ) -> tuple[str, dict[str, Any]] | None:
        """民営工場の工事を始める。建てられなければ、そのわけ（_finance）。

        portion は小さく建てる大きさ（FM-85。全力の 1 つ分に対する 1000 分の 1）。新しく建てる
        施設と、小さく建てた施設の建て増しの工事に PART として付け、動き出しの支払いと審査の利益も
        その大きさで見る。

        hookup は引き込みの送電線（grid_hookup。FM-84）。その資材と人手を工事に足し、完成のときに
        送電網を引く（建設費 capital にはもう足してある）。小さく建てる工場も線は全部の長さで、
        資材と人手は大きさで割らない。

        earnings を渡すと、融資の審査の返済の余裕をその利益で見る（組の原料の工場。FM-72）。

        prefer は組で建てた原料の工場の企業（FM-72）。その企業が出せればその企業が出し、出せずに
        資本家階級が出すなら、建てた工場をその企業に入れる（資本家階級が企業に増資して建てる）。

        grade を渡すと、そのマスの農場の段階を上げる工事（W-190。上げる先の段階と、上げた後の
        変動費の利益）。動いている農場の工事なので、動き出すときの運転資金は要らない。
        grade_part は工事の機械の割合（FM-104）、price_earnings は値下がり後の利益（BK-60）。

        subsidy は設備投資補助の（率, 先に払う額）。先に払う額は工事を始めるときに補助金の予算から
        払い（建設費の残りだけを集めて、工事の途中で資金が尽きないように）、完成のときに精算する。
        """
        defs, config = ctx.defs, ctx.config
        wage = island.economy.average_wage
        if grade is None:
            probe = productivity.probe(island, defs, config, kind, rname, pos, part=portion)
            probe = producer_services.at_going_pay(island, config, probe, defs)
            prices = producer_services.entry_prices(island, defs, config, probe, prices, ctx.turn)
            if earnings is None:
                earnings = variable_profit(defs, config, probe, prices, wage, rate)
            # 資材の値上がりに備えて建設費を1割多めに用意し、動き出すときの支払い
            # （opening_turns ターン分。FM-98）も合わせて調達する
            start = operating_cost(defs, config, probe, prices, wage, rate)
        else:
            earnings, start = grade[1], 0
        amount = capital + capital // 10 + start * opening_turns(config)
        target = fac.expansion_target(island, kind, *pos)
        if target is not None and grade is None:
            # 建て増す施設の今の利益も返済に充てられる（段階を上げる工事の利益 grade[1] は、上げた
            # 後の農場の全部の利益なので、今の利益を足すと二重になる）
            earnings += variable_profit(
                defs, config, target, prices, target.economy.get("wage", wage), rate
            )
        plan = self._finance(
            island,
            ctx,
            amount,
            earnings,
            kind,
            target,
            prefer=prefer,
            price_earnings=price_earnings,
        )
        if isinstance(plan, tuple):
            return plan
        payer, firm = island.scratch.pop("entry_investor", None) or (household(OWNERS), None)
        if target is not None:  # 建て増し（段6 A3）: 出資するのは建て増す施設の持ち主
            payer, firm = owner_entity(target), None
            share = amount - sum(p for _, p, _ in plan)
            have = ledger.money(island, payer)
            if payer == household(OWNERS):  # 資本家階級は暮らしの分を残す（FM-58）
                have = owners_spare(island, ctx.defs, ctx.config)
            if grade is not None and have < share and payer != household(OWNERS):
                # 農場の企業の手元は小さいので、足りない分は資本家階級が企業に増資して出す
                # （暮らしの分を残した預金から。FM-58）
                top = share - have
                if owners_spare(island, ctx.defs, ctx.config) >= top:
                    paid = True
                    if companies.is_firm(payer):  # 増資の分の新しい株を名簿に付ける（SM-01）
                        par = config.get("stocks.par")
                        number = companies.number_of(payer)
                        # 1 株に満たない増資は受けない（お金は動かない）
                        paid = shares.subscribe(island, number, household(OWNERS), top, par) > 0
                    else:
                        invest(island, household(OWNERS), payer, top)
                    if paid:
                        have = share
            if have < share:
                args = {"need": share, "have": have, "loan": amount - share, "pledge": 0}
                return ("owners_short", args)
        if target is None and defs.facilities[kind].get("zone") == ZONE_OFFICE:
            island.tile(*pos).zone = ZONE_OFFICE  # 空き地に建てるときはオフィス街にする（PS-05）
        tileless = retail.is_shop(defs, kind) or target is not None
        at = retail.tileless_position(island) if tileless else pos
        f = Facility(
            id=island.next_facility_id(),
            kind=kind,
            x=at[0],
            y=at[1],
            recipe=rname,
            owner=OWNER_PRIVATE,
            accounting=ACCOUNTING_SELF,
            economy={"capital": 0},
            ext={"private_entry": True},
        )
        if portion != fac.FULL:  # 小さく建てる（FM-85）: 工事も施設もその大きさ
            f.ext[fac.PART] = portion
        if retail.is_shop(defs, kind) or target is not None:
            f.ext[fac.SITE] = [pos[0], pos[1]]
        elif grade is None and needs_site_work(island, defs, config, kind, pos):
            # 工業団地の外の空き地: 造成の資材と作業員を足し、工期を延ばす（FM-61）。小さく建てる
            # 工場（FM-85）は、その大きさの分
            works = config.get("firms.site_work")
            f.ext[fac.SITE_WORK] = {
                "labor": fac.by_part(int(works["labor"]), portion),
                "materials": {
                    g: fac.by_part(int(q), portion) for g, q in works["materials"].items()
                },
            }
            turns = defs.facilities[kind]["construction"]["turns"] + works["turns"]
            f.ext["build_total"] = turns * fac.FULL
        if hookup and not tileless and grade is None:
            # 引き込みの送電線（FM-84）: 人手は工期の全部に割って足す
            turns = -(-fac.total_progress(defs, f) // fac.FULL)
            f.ext[fac.HOOKUP] = {
                "tiles": [list(t) for t in hookup["tiles"]],
                "labor": -(-int(hookup["labor"]) // max(1, turns)),
                "materials": dict(hookup["materials"]),
            }
        if target is not None:
            f.ext[fac.EXPANDS] = target.id
            if grade is not None:
                step = fac.grade_steps(defs, kind)[grade[0] - 1]
                f.ext[fac.GRADE_TO] = grade[0]
                if grade_part is not None:
                    f.ext[fac.PART] = grade_part
                f.ext["build_total"] = step["turns"] * fac.FULL
            elif fac.PART in target.ext:  # 小さく建てた施設の建て増し（FM-85）: 資材は新品の差で
                f.ext[fac.PART_FROM] = fac.size_of(target) * fac.part_of(target)
            if "firm" in target.economy:
                f.economy["firm"] = target.economy["firm"]
        else:
            assign_serial(island, f)
        plan_own_materials(island, defs, config, f)  # 資材をその場で作るか（W-289）
        f.ext["material_estimate"] = site_material_cost(island, defs, config, f)
        island.facilities.append(f)
        entity = facility_entity(f.id)
        direct = 0
        if target is None:
            direct = self._draw_pool(island, entity)
            self._borrow_on_shares(island, ctx, payer)
            _owners_ready(island, ctx, payer, amount - direct - sum(p for _, p, _ in plan))
        invest(island, payer, entity, amount - direct - sum(p for _, p, _ in plan))
        if target is None:
            companies.invested(island, firm, f, ctx.turn)
            if prefer is not None and firm is None and payer == household(OWNERS) and direct <= 0:
                # 組の原料の工場と同じ企業に（FM-72）。ほかの会社がじかに出資したときは、組の
                # 企業に入れず新しい企業にする（出した会社が組の企業の株主になって、持ち合いの
                # 輪ができないように。SM-17）
                companies.join(island, f, prefer, config.get("stocks.par"))
            self._join_pooled(island, ctx, f, direct)
        turns = config.get("loans.construction_turns")
        far = 10**9  # 元金は工事が済んでから返す（工事の段で返し始めるターンを決める）
        for bank, loan, loan_rate in plan:
            purpose = banks.CONSTRUCTION
            banks.lend(island, bank, entity, loan, purpose, turns, ctx.turn, loan_rate, far)
        rate_of_subsidy, upfront = subsidy
        payer = Payer(ledger.GOV, SUBSIDIES)
        upfront = min(upfront, funds.available(island, payer))
        if rate_of_subsidy:
            f.ext["subsidy_rate"] = rate_of_subsidy
        if upfront > 0:
            funds.pay(island, payer, entity, upfront, "subsidy")
            f.ext["subsidy_paid"] = upfront
        freight_rates.forget(island)
        if grade is not None:
            step = fac.grade_steps(defs, kind)[grade[0] - 1]
            args = {"facility": kind, "x": pos[0], "y": pos[1], "grade": step["name"]}
            island.log.append(LogEntry("grade_started", args))
            return None
        args = {"facility": kind, "x": pos[0], "y": pos[1], "amount": amount + max(0, upfront)}
        if portion != fac.FULL:  # 小さく建てる・小さく建てた施設の建て増し（FM-85）
            args["share"] = fac.percent(portion)
            entry = "private_growth" if target is not None else "private_entry_small"
            island.log.append(LogEntry(entry, args))
        else:
            island.log.append(LogEntry("private_entry", args))
        stats = island.stats
        stats["firms.entered"] = stats.get("firms.entered", 0) + 1
        return None

    def _take_over_shipping(self, island: IslandState, ctx: StageContext) -> None:
        """国営の海運業の政府引き取り（W-308 の 0。切り替え trade.shipping_reentry）。

        差し押さえ中の国営の海運業を、政府が売り値で引き取る（国の海運会社の救済）。民営の
        居抜きの売りの輪（_sell_on_sale）には入れず、別の道にする。成立は、売り値と引き継ぎ
        直後の燃料・賃金の不足分を国庫から出せるときだけ。出せない間は管財が続き、取り壊しに
        至ったら船は国の倉庫へ行く（trade/reentry.py の 1）。成約は 1 回で確定させる: 代金を
        施設に入れ、管財人の運転資金と請求を清算し（close_foreclosure）、持ち主を国に戻して
        管財を解き、不足分を出資で足す。施設の番号と船団はそのまま残る。"""
        config = ctx.config
        if not trade_reentry.enabled(config):
            return
        for f in sorted(island.facilities, key=lambda f: f.id):
            if not trade.is_shipping(config, f) or f.owner != OWNER_STATE:
                continue
            if not in_receivership(f) or not f.built:
                continue
            price = receivership.asking_price(config, f, ctx.turn)
            if price is None:
                continue
            entity = facility_entity(f.id)
            short = max(
                0,
                trade_reentry.operating_need(island, config, f) - ledger.money(island, entity),
            )
            if funds.available(island, Payer(ledger.GOV)) < price + short:
                continue  # 国庫から出せない間は管財を続ける
            own = ledger.money(island, entity)
            funds.pay(island, Payer(ledger.GOV), entity, price, "foreclosure_sale")
            close_foreclosure(island, f, own + price, "foreclosure_sale")
            restart(island, ctx, f, OWNER_STATE, price, True)
            if short > 0:
                invest(island, ledger.GOV, entity, short)
            trade_reentry.record_transfer(island, f, ledger.GOV, ctx.turn)
            island.log.append(
                LogEntry(
                    "shipping_state_takeover",
                    {**fac.where(f), "price": price},
                )
            )
            stats = island.stats
            stats["firms.resold"] = stats.get("firms.resold", 0) + 1

    def _sell_on_sale(self, island: IslandState, ctx: StageContext, slots: int) -> int:
        """居抜きの売り（FM-60。2026-11-10）: 差し押さえた施設（管財人のもと）と閉鎖に入った施設を、
        資本家階級（同業の企業を先に。元の企業は買い手にしない）が、新しく建てる参入と同じ物差しで
        買う。「年の利益 ÷（売り値 ＋ 傷んだ設備を直す代金 ＋ 在庫の値打ち）」が参入に要る利益率を
        超える施設を、見込みの大きい順に slots 件まで買う。売れた件数を返す。

        年の利益は、管財人が動かしている施設なら直近 firms.ebitda_turns の実際の稼ぎ（売れ行きと
        抱えた人の賃金の入った営業の現金収支）から、止まった施設と閉鎖に入った施設なら新しく建てる
        参入と同じ見込みの利益 × 売れる見込みの割合（参入の合図がなければ 0 で、買わない）から出す
        （どちらも設備の年の傷みと法人税を引く。式 entry_return と同じ形）。全力の利益で見ると、
        売れずに閉じた施設が買われてはまた閉じるくり返しになる。民営の参入が許されない施設（混合
        経済の基幹産業）は、国有化でだけ買える。"""
        defs, config = ctx.defs, ctx.config
        threshold = self._threshold(island, ctx)
        if slots <= 0 or threshold == float("inf"):
            return 0
        settings = config.get("firms")
        prices = average_prices(island, settings["price_turns"])
        signals = producer_services.signal_prices(config, prices)  # 合図は定価の財の値段を見ない
        wage = island.economy.average_wage
        rates = freight_rates.facility_rates(island, defs, config)
        shortages = island.economy.finance.get("shortages", {})
        demand = island.economy.finance.get("demand", {})
        spare = self._spare(island, ctx)
        capacity = self._capacity(island, ctx)
        supplied = self._supplied(island, ctx)
        tax = island.policy.corporate_tax / BASIS
        keep = settings["ebitda_turns"]
        hookup_on = config.get("firms.grid_hookup")
        unplugged: set[int] | None = None
        offers = []
        for f in sorted(island.facilities, key=lambda f: f.id):
            if not is_on_sale(f) or not f.built:
                continue
            # 海運業の再参入（W-308 の 0）: 差し押さえ中の海運業だけ、この経路の中では「マスが
            # あること」と private_allowed を見ない（マスを持たず、民間が建てられない分類のため、
            # ふつうの輪では必ず落ちる）。国営の海運業は政府の引き取り（_take_over_shipping）の
            # 担当なので、ここでは買わない
            reentry_ship = trade_reentry.in_path(config, f)
            if reentry_ship:
                if f.owner != OWNER_PRIVATE:
                    continue
            elif not fac.on_map(f):
                continue
            elif f.owner != OWNER_PRIVATE or not private_allowed(defs, island, f.kind):
                continue
            if hookup_on:
                # 発電所のある送電網につながっていない施設は、買っても動けないので買わない（FM-84）
                if unplugged is None:
                    unplugged = unplugged_users(island, defs, config.get("power.good"))
                if f.id in unplugged:
                    continue
            price = receivership.asking_price(config, f, ctx.turn)
            if price is None:
                continue
            recipe = fac.recipe_of(defs, f)
            rate = rates.get(f.id, 0)
            bought = _as_restarted(island, ctx, f)
            after = equipment.as_repaired(config, bought)  # 直した後の姿で見る（FM-108）
            profit = variable_profit(defs, config, after, prices, wage, rate)
            scrap = round(config.get("equipment.scrap") * fac.FULL)
            if equipment.condition(f) < scrap and not equipment.worthwhile(
                defs, config, f, profit, prices
            ):
                # 直す採算の合わないまま傷みきった施設は、買っても直さずすぐまた閉じるので買わない
                continue
            repair = equipment.value(equipment.shortfall(defs, f), prices)
            held = banks.inventory_value(island, f)
            capital = price + repair + held
            if in_receivership(f):
                history = banks.ebitda(f)[-keep:]
                if len(history) < keep:
                    continue  # 管財人のもとの稼ぎを見てから値を付ける
                if reentry_ship:
                    # 海運業の年の傷みは、船の減価（船の値段 × 隻数 ÷ 寿命の年数分）
                    vessel = trade.ships.ship_value(
                        island, defs, config, prices.get(config.get("trade.ship_good"), 0)
                    )
                    worn = (
                        money_of(vessel, trade.ships.fleet(f))
                        * YEAR
                        // max(1, config.get("trade.ship_life"))
                    )
                else:
                    worn = equipment.yearly_wear(defs, config, f.kind, prices)
                r = (YEAR * sum(history) / len(history) - worn) * (1 - tax) / max(1, capital)
            else:
                optional = set(recipe.get("optional_inputs", ()))  # 店の包装は待たない（FM-67）
                if set(recipe.get("inputs", {})) - optional - supplied or self._inputs_short(
                    recipe, shortages, settings
                ):
                    continue  # 原料が島で手に入らない
                pay = producer_services.entry_pay(island, defs, config, f.kind)
                cost = unit_cost(defs, config, f.kind, recipe, prices, wage, engineer_wage=pay)
                if retail.sells_retail(defs, config, f):  # 店は小売りの合図だけで見る（FM-69）
                    fill = self._shop_fill(
                        island, ctx, recipe, shortages, demand, capacity, prices, cost
                    )
                else:
                    fill = self._plant_fill(
                        island,
                        ctx,
                        f.kind,
                        recipe,
                        shortages,
                        demand,
                        capacity,
                        signals,
                        cost,
                        spare,
                    )
                if fill <= 0:
                    continue  # 参入の合図（品切れか高い値段）がない
                estimate = ctx.formula("entry_return")(
                    island, ctx, f.kind, f.recipe, prices, rate, capital, (f.x, f.y)
                )
                r = estimate * fill
            if r > threshold:
                offers.append((r, f.id))
        sold = 0
        for _, fid in sorted(offers, key=lambda o: (-o[0], o[1])):
            if sold >= slots:
                break
            f = island.facility(fid)
            if f is not None and self._buy_on_sale(island, ctx, f, prices, wage, rates):
                sold += 1
        return sold

    def _buy_on_sale(
        self,
        island: IslandState,
        ctx: StageContext,
        f: Facility,
        prices: dict[str, int],
        wage: int,
        rates: dict[int, int],
    ) -> bool:
        """売りに出ている施設 f を、資本家階級（元の企業は除く）が買う。代金（売り値 ＋ 在庫の
        値打ち）と動き出すときの支払いを、参入と同じく出資と建設資金の融資で集める（FM-17・
        FM-55・FM-56）。
        管財人の施設は、代金と施設の預金から管財人の運転資金を先に返し、残りを倒産の分け方で分ける。
        閉鎖に入った施設は、代金と預金で未払い賃金・税と借入を返し（返しきれない借入は貸し倒れ）、
        前の出資を消して残りを持ち主に返す。"""
        config = ctx.config
        price = receivership.asking_price(config, f, ctx.turn) or 1
        paid = price + banks.inventory_value(island, f)
        rate = rates.get(f.id, 0)
        restarted = _as_restarted(island, ctx, f)
        earnings = variable_profit(ctx.defs, config, restarted, prices, wage, rate)
        reentry_ship = trade_reentry.in_path(config, f)
        if reentry_ship:
            # 海運業は作り方を持たず変動費の利益では測れないので、買い手の融資の審査は管財人の
            # もとの実際の稼ぎ（売りの輪の値踏みと同じ記録）で見る（W-308 の 0）
            history = banks.ebitda(f)
            if history:
                earnings = sum(history) // len(history)
        start = operating_cost(ctx.defs, config, restarted, prices, wage, rate)
        amount = paid + start * config.get("firms.operating_turns")
        seized = f.economy.get(SEIZED)
        before = seized.get("owner") if isinstance(seized, dict) else owner_entity(f)
        exclude = (
            int(before[5:]) if isinstance(before, str) and before.startswith("firm:") else None
        )
        plan = self._finance(island, ctx, amount, earnings, f.kind, exclude=exclude, buyout=True)
        if isinstance(plan, tuple):
            return False
        payer, firm = island.scratch.pop("entry_investor", None) or (household(OWNERS), None)
        entity = facility_entity(f.id)
        running = in_receivership(f)
        own = ledger.money(island, entity)
        old_loans = [x.id for x in banks.loans_by_borrower(island, entity)]
        if not seized:
            # 閉鎖に入った施設: 前の持ち主の出資を消し、企業を抜ける（買い手の出資と分けるため）
            cancel_equity(island, entity)
            companies.leave(island, f)
        direct = self._draw_pool(island, entity)
        self._borrow_on_shares(island, ctx, payer)
        _owners_ready(island, ctx, payer, amount - direct - sum(p for _, p, _ in plan))
        invest(island, payer, entity, amount - direct - sum(p for _, p, _ in plan))
        turns = config.get("loans.construction_turns")
        grace = ctx.turn + 1 + config.get("loans.grace_turns")
        for bank, loan, loan_rate in plan:
            purpose = banks.CONSTRUCTION
            banks.lend(island, bank, entity, loan, purpose, turns, ctx.turn, loan_rate, grace)
        if seized:
            close_foreclosure(island, f, own + paid, "foreclosure_sale")
        else:
            settle_closing(island, f, own + paid, old_loans, before)
        restart(island, ctx, f, OWNER_PRIVATE, price, running)
        companies.invested(island, firm, f, ctx.turn)
        self._join_pooled(island, ctx, f, direct)
        if reentry_ship:
            # 移管の台帳（施設の番号・買い手・移ったターン・船団の組。W-308 の 0）
            trade_reentry.record_transfer(island, f, owner_entity(f), ctx.turn)
        f.economy["entered"] = ctx.turn
        island.log.append(LogEntry("foreclosure_sold", {**fac.where(f), "price": paid}))
        stats = island.stats
        stats["firms.resold"] = stats.get("firms.resold", 0) + 1
        return True

    # --- 民間銀行の参入 ---------------------------------------------------------------

    def _bank_entry(self, island: IslandState, ctx: StageContext) -> None:
        """民間銀行の参入。参入できる政策（自由か、免許を出した許可制）なのに開業しなかったときは、
        そのわけを economy.finance["bank_entry_block"] に残し、わけが変わったらログで知らせる。"""
        finance = island.economy.finance
        reason = self._open_private_bank(island, ctx)
        if reason is None:
            finance.pop("bank_entry_block", None)
            return
        key, args = reason
        before = finance.get("bank_entry_block") or {}
        finance["bank_entry_block"] = {"reason": key, "args": args}
        if before.get("reason") != key:
            island.log.append(
                LogEntry(
                    "bank_entry_blocked",
                    {"reason": f"bank_block_{key}", "reason_args": dict(args)},
                )
            )

    def _open_private_bank(
        self, island: IslandState, ctx: StageContext
    ) -> tuple[str, dict[str, Any]] | None:
        """条件がそろえば民間銀行を開業させる。参入できる政策なのに開業しなければ、そのわけ。"""
        config = ctx.config
        finance = island.economy.finance
        rule = entry_policy(island, ctx)
        licensed = finance.get("bank_license", False)
        if rule == "closed" or (rule == "license" and not licensed):
            return None
        current = banks.bank_list(island)
        # 銀行が合併した後 1 年は、同じ島へ新しい銀行が入らない（回7 後半。合併で減った分にすぐ
        # 入り、また弱って合併するのを繰り返さないように）
        merged = finance.get("bank_merged")
        if merged is not None and ctx.turn - merged < YEAR:
            return ("merged", {"turns": ctx.turn - merged})
        if len(current) >= config.get("banking.max_banks"):
            finance.pop("bank_license", None)
            return ("max_banks", {"count": len(current)})
        total = sum(banks.deposits_of(island, b) for b in current)
        capital = part(total, to_basis(config.get("banking.entry_capital")))
        share = total // (len(current) + 1)
        if rule == "free" and not licensed:
            if not current or share <= config.get("banking.entry_deposits"):
                need = config.get("banking.entry_deposits")
                return ("deposits_low", {"share": share, "need": need})
            # 開業した銀行は預金金利を政策金利まで上げて預金を集める。今の銀行がもう政策金利を
            # 付けていれば（政策金利 0% など）、預金は移ってこない（預金のない銀行が赤字で破綻した）
            best = max(banks.deposit_rate_of(island, b) for b in current)
            if island.policy.policy_rate <= best:
                rate = round(island.policy.policy_rate * 100 / BASIS, 2)
                return ("no_rate_room", {"rate": rate})
            line = island.policy.policy_rate / BASIS + config.get("banking.entry_roe_margin")
            if self._entry_profit(island, ctx, current, share) * YEAR <= line * max(1, capital):
                return ("unprofitable", {})
        kind = config.get("banking.facility")
        spot = None
        occupied = island.facilities_by_tile()
        for tile in island.tiles:
            if tile.zone == ZONE_OFFICE and (tile.x, tile.y) not in occupied:
                if fac.placement_problem(ctx.defs, island, kind, tile.x, tile.y) is None:
                    spot = (tile.x, tile.y)
                    break
        if spot is None:
            return ("no_office", {})
        if OWNERS not in island.economy.households:
            return ("no_owners", {})
        have = owners_spare(island, ctx.defs, config)
        if have + founders_room(island, ctx.defs, config) < capital or capital <= 0:
            return ("owners_short", {"need": capital, "have": have})
        draw_founders(island, ctx.defs, config, capital, have)
        finance.pop("bank_license", None)
        bank = open_bank(island, ctx, spot, OWNER_PRIVATE)
        invest(island, household(OWNERS), ledger.bank_entity(bank.id), capital)
        bank.economy["deposit_goal"] = share
        island.log.append(LogEntry("bank_opened", {"x": spot[0], "y": spot[1], "capital": capital}))
        return None

    @staticmethod
    def _entry_profit(
        island: IslandState, ctx: StageContext, current: list[str], share: int
    ) -> float:
        """預金 share を集めた新しい銀行の1ターンの利益の見込み: 今ある銀行の「職員の賃金を払う
        前の利益 ÷ 預金」を当てはめ、自分の職員の賃金を引く。"""
        earned = deposits = 0.0
        for bank in current:
            f = banks.facility_of(island, bank)
            profits = (f.economy.get("profits") or []) if f is not None else []
            if f is None or not profits:
                continue
            earned += sum(profits) / len(profits) + f.workers * f.economy.get("wage", 0)
            deposits += banks.deposits_of(island, bank)
        if deposits <= 0:
            return 0.0
        kind = ctx.config.get("banking.facility")
        payroll = fac.workers_needed(ctx.defs, kind) * island.economy.average_wage
        return share * earned / deposits - payroll


def _missing(finance: dict[str, Any]) -> set[str]:
    """島で品切れの財: 直近 firms.price_turns ターン（記録の長さ）に1つも売りに出ず、買いたい人の
    いた財（回4）。"""
    supply = finance.get("supply", {})
    return {
        g
        for g, wanted in finance.get("demand", {}).items()
        if any(wanted) and not any(supply.get(g, []))
    }


def _price_to_fill(offers: list[tuple[int, int]], need: int) -> int:
    """売れ残り（言い値と量。安い順）から need だけ買うときに払う、一番高い言い値。足りなければ
    全部買うときの値段、売れ残りが無ければ 0（MI-74）。"""
    for ask, qty in offers:
        need -= qty
        if need <= 0:
            return ask
    return offers[-1][0] if offers else 0


def _spare(finance: dict[str, Any], good: str) -> float:
    """直近の、島の市場に売りに出た量の平均 − 買いたい量の平均（1000 分の 1）。"""
    supply = finance.get("supply", {}).get(good, [])
    demand = finance.get("demand", {}).get(good, [])
    average = sum(supply) / len(supply) if supply else 0.0
    return average - (sum(demand) / len(demand) if demand else 0.0)


def open_bank(island: IslandState, ctx: StageContext, pos: tuple[int, int], owner: str) -> Facility:
    """銀行を開業させる（資本は呼ぶ側が出資する）。"""
    config = ctx.config
    f = island.facility_at(*pos)
    if f is None:
        f = Facility(
            id=island.next_facility_id(),
            kind=config.get("banking.facility"),
            x=pos[0],
            y=pos[1],
            owner=owner,
            accounting=ACCOUNTING_SELF,
            built=True,
        )
        assign_serial(island, f)
        island.facilities.append(f)
    f.owner = owner
    f.accounting = ACCOUNTING_SELF
    init_facility(
        island, ctx.defs, config, f, dict(island.economy.prices), island.economy.average_wage
    )
    f.economy["deposit_rate"] = island.policy.deposit_rate
    f.economy["margin"] = to_basis(config.get("banking.margin"))
    if f.id not in island.economy.banks:
        island.economy.banks.append(f.id)
    return f


def firm_repays_closing(island: IslandState, f: Facility) -> None:
    """閉鎖を終える民営の施設の借入を、属する企業が返す（FM-89。切り替え firms.closing_repay）。

    先に施設の預金で未払いの賃金と税を払い（借入より先。remove_facility と倒産と同じ順）、借入と
    未払いの残りに預金が足りなければ、民営の企業の預金（未払いの税の分は残す。companies.spare）で
    全部を払えるときだけ、その差を企業から回す（内部補助。companies.draw）。全部を払えない企業から
    は回さない（回しても倒産は避けられず、貸し手に早く渡るだけで、企業のほかの施設の元手が減る。
    不足は今までどおり倒産の後に企業への担保のない債権になる。FM-65）。現実の会社も、工場を閉める
    ときは会社の借入として自分の預金で返し、返せないときだけ貸し手が担保を取る。"""
    entity = facility_entity(f.id)
    payer = Payer(entity)
    arrears.settle(island, payer)
    need = (
        banks.debt_of(island, entity)
        + arrears.total(island, entity)
        + arrears.total(island, entity, arrears.TAX_ARREARS)
        - ledger.money(island, entity)
    )
    number = companies.private_firm_of(island, f)
    if need <= 0 or number is None or companies.spare(island, number) < need:
        return
    moved = companies.draw(island, f, need)
    arrears.settle(island, payer)
    stats = island.stats
    stats["firms.closing_repaid"] = stats.get("firms.closing_repaid", 0) + moved


def remove_facility(island: IslandState, ctx: StageContext, f: Facility) -> None:
    """閉鎖した民営施設の在庫を国が市場の値段で引き取り、預金を未払い賃金 → 未払いの税 → 借入の
    順に払って残りを出資者に返し、出資を消して、在庫を国の倉庫に移して取り除く。"""
    from hakoniwa_core.modules.construction import close_accounts, sell_leftover_stock

    # まだ働いている人は全員解雇し、手当を払う（預金の分け方より先。LB-43）
    dismissal.on_removal(island, ctx.defs, ctx.config, f, ctx.turn)
    ship_orders.cancel_all(island, ctx.config, f)  # 造船所の前注文は取り消し、前払いを返す（FX-60）
    sell_leftover_stock(island, f)
    close_accounts(island, f)
    take_over_stock(island, ctx, f)
    recycling.scrap_facility(island, ctx.defs, ctx.config, f)  # 残った設備の金属（FM-88）
    fac.vacate(island, f)
    freight_rates.forget(island)


def take_over_stock(island: IslandState, ctx: StageContext, f: Facility) -> None:
    """取り除く施設の在庫を国の倉庫に移し、売れるまで島の市場の値段で売りに出す（回6。閉じた製材所の
    木材が国の倉庫に眠り、木材を作る人がいなくなった島で、漁港や農場が設備を直せずに飢饉になった。
    国が引き取った在庫は、国が持つと決めた備蓄ではないので、市場に戻す）。国が決まった買い・備蓄・
    売りの契約で持つと決めた品目は、その分を倉庫に残して残りだけ売りに出す（FS-30。報告 #9: 全部を
    売りに出すと、同じ品目の決まった買いが「逆の向きの注文」で休み、倉庫が尽きて契約が届かなかった）。"""
    held = {good: stock.total(island.warehouse, good) for good in f.stock}
    moved = stock.move_to_warehouse(f.stock, island.warehouse, ctx.turn, ctx.defs.goods)
    for good, qty in sorted(moved.items()):
        if qty <= 0:
            continue
        sell = qty - standing.kept_on_take_over(island, good, held.get(good, 0), qty)
        if sell > 0:
            send_to_market(island, good, sell)


def settle_closing(
    island: IslandState, f: Facility, pool: int, old_loans: list[int], owner: str
) -> None:
    """閉鎖に入って売れた施設の代金と預金 pool を、未払い賃金 → 未払いの税 → 前からの借入
    （old_loans。残りの割合で）の順に払い、返しきれない借入は貸し倒れにして、残りを前の持ち主
    owner に返す（FM-60）。"""
    entity = facility_entity(f.id)
    pool = min(pool, ledger.money(island, entity))
    claims = arrears.write_off(island, entity)
    left = arrears.pay_claims(island, entity, pool, claims, lambda _bank, _value: None)
    loans = [x for x in banks.loans_by_borrower(island, entity) if x.id in set(old_loans)]
    owed = {x.id: banks.outstanding(island, x) for x in loans}
    total = sum(owed.values())
    use = min(left, total)
    paid = 0
    for i, loan in enumerate(loans):
        share = use - paid if i == len(loans) - 1 else use * owed[loan.id] // max(1, total)
        share = min(share, owed[loan.id])
        banks.repay(island, loan, share)
        paid += share
    for loan in loans:
        banks.write_off(island, loan, banks.outstanding(island, loan))
    banks.drop_settled(island)
    left -= paid
    if left > 0:
        ledger.pay(island, entity, owner, left, "equity_return")


def _as_restarted(island: IslandState, ctx: StageContext, f: Facility) -> Facility:
    """売りに出ている施設 f を、買った後の技術者の賃金で見積もる形（FM-101）。止まっている施設は、
    買われると前の賃金を捨てて動き出す（restart）ので、新しく建てる施設と同じ目安で雇うとする。管財人が
    動かしている施設は、今の賃金のまま引き継がれる。"""
    if in_receivership(f) or not engineer_pay.entry_enabled(island, ctx.defs, ctx.config, f.kind):
        return f
    return producer_services.at_going_pay(island, ctx.config, f, ctx.defs)


def restart(
    island: IslandState,
    ctx: StageContext,
    f: Facility,
    owner: str,
    price: int,
    running: bool = False,
) -> None:
    """売れた施設を新しい持ち主の下で動き出させる（設備の額は買った値段にする）。管財人が動かして
    いた施設（running）は、働き手・操業目標・賃金をそのまま引き継いで動き続ける（FM-60）。止まって
    いた施設は、少しずつ動き出す。firms.receiver_awaits_cargo が入なら、止まっていた商社も荷の記録
    を引き継ぐ（FM-83。_trade_records）。"""
    f.owner = owner
    f.accounting = default_accounting(ctx.defs, island, f.kind, owner)
    power_fuel.reset_book(ctx.defs, f, island.economy.prices)
    for key in ("closing", "idle_turns", "loss_streak", "loss_turns", "ebitda", SEIZED):
        f.economy.pop(key, None)
    f.economy.pop(trade_traders.MARGINS, None)
    f.economy.pop(receivership.SALE_BOOK, None)
    if running:
        f.economy["capital"] = price
        f.economy["depreciated"] = 0
        freight_rates.forget(island)
        return
    worn = equipment.keep(f)  # 設備は傷んだまま引き継ぐ（回6）
    records = _trade_records(ctx.config, f)
    init_facility(
        island, ctx.defs, ctx.config, f, dict(island.economy.prices), island.economy.average_wage
    )
    f.economy.update(worn)
    f.economy.update(records)
    f.economy["capital"] = price
    step = round_money(ctx.config.get("market.target_step") * fac.FULL + 0.5)
    f.economy["target"] = step
    f.status = stops.STARTING
    freight_rates.forget(island)


def _trade_records(config: GameConfig, f: Facility) -> dict[str, Any]:
    """止まっていた商社が持ち主を替えて動き出すときに引き継ぐ荷の記録（FM-83。W-351。
    firms.receiver_awaits_cargo が入のときだけ。切なら空で、前のまま記録は消える）。

    商社の荷の記録（財ごとの向き・仕入れ値・手元と運ぶ途中の荷の量）は経済の欄の trade にあり、
    動き出させるときの init_facility が経済の欄を作り直すと消える。荷そのもの（手元の在庫と船の上の
    荷）は施設に残るので、記録が消えると、手元の荷も後から着いた荷も向きのないまま売りに出され
    ない。清算に移った商社（FM-78）が荷を待つ間（FM-83）に売れたり国有化されたりすると当たる
    （2026-12-20 のネオンの見直し #9508 の 2）。狙う量は 0 にして（stop_buying）、仕入れは次の貿易の
    段で見直す（動き出したばかりの施設と同じく、持っている荷を売るところから始める）。"""
    if not config.get("firms.receiver_awaits_cargo") or not trade.is_trader(config, f):
        return {}
    records = f.economy.get("trade")
    if not records:
        return {}
    trade_traders.stop_buying(f)
    return {"trade": records}


# --- 命令: 指定 ---------------------------------------------------------------------

ZONES = {
    "industrial": ZONE_INDUSTRIAL,
    "office": ZONE_OFFICE,
    "commercial": ZONE_COMMERCIAL,
    "none": ZONE_NONE,
}


def check_set_zone(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    if payload["zone"] not in ZONES:
        raise OrderFailed("reason_invalid_payload")
    occupied = island.facilities_by_tile()
    for x, y in payload["tiles"]:
        if not island.in_bounds(x, y):
            raise OrderFailed("reason_out_of_bounds")
        if not fac.is_land(defs, island.tile(x, y).terrain):
            raise OrderFailed("reason_not_land", x=x, y=y)
        if island.capital == (x, y):
            raise OrderFailed("reason_zone_capital", x=x, y=y)
        here = occupied.get((x, y))
        if here is not None and defs.facilities[here.kind].get("category") == "housing":
            raise OrderFailed("reason_zone_town", x=x, y=y)


def set_zone(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """マスを工業団地・オフィス街に指定する・解除する（建っている施設はそのまま）。"""
    zone = ZONES[payload["zone"]]
    tiles = sorted({(x, y) for x, y in payload["tiles"]})
    for x, y in tiles:
        island.tile(x, y).zone = zone
    kind = "zone_cleared" if zone == ZONE_NONE else "zone_set"
    island.log.append(LogEntry(kind, {"count": len(tiles), "zone": f"zone_{zone or 'none'}"}))


# --- 命令: 国有化と民営化 ---------------------------------------------------------


def _owned_facility(island: IslandState, payload: dict[str, Any], defs: Defs) -> Facility:
    f = island.facility_at(payload["x"], payload["y"])
    if f is None or defs.facilities[f.kind].get("buildable") is False and f.kind != "transport":
        raise OrderFailed("reason_no_facility")
    if not f.built:
        raise OrderFailed("reason_under_construction", facility=f.kind)
    if defs.facilities[f.kind].get("category") == "finance":
        raise OrderFailed("reason_bank_ownership")
    return f


def check_nationalize(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    f = _owned_facility(island, payload, defs)
    if f.owner != OWNER_PRIVATE and "foreclosed" not in f.economy:
        raise OrderFailed("reason_not_private", facility=f.kind)
    # 議会にかける前に、今の国庫で買い取れるかを見る（実行のときにも見直す）
    price = _nationalize_price(island, f)
    if funds.available(island, Payer(ledger.GOV)) < price:
        raise OrderFailed("reason_treasury_short", amount=price)


def _nationalize_price(island: IslandState, f: Facility) -> int:
    """国有化の値段: 純資産（差し押さえ中なら銀行の売り値）。"""
    seized = f.economy.get("foreclosed")
    return seized["price"] if seized else banks.net_assets(island, f, facility_entity(f.id))


def nationalize(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """民営の施設を純資産で政府が買い取る（借入は引き継ぐ）。差し押さえ中の施設は銀行から売り値で買う。"""
    f = island.facility_at(payload["x"], payload["y"])
    assert f is not None
    entity = facility_entity(f.id)
    seized = f.economy.get("foreclosed")
    price = _nationalize_price(island, f)
    payer = Payer(ledger.GOV)
    if funds.available(island, payer) < price:
        raise OrderFailed("reason_treasury_short", amount=price)
    if seized:
        running = in_receivership(f)
        own = ledger.money(island, entity)
        funds.pay(island, payer, entity, price, "nationalization")
        close_foreclosure(island, f, own + price, "foreclosure_sale")
        restart(island, ctx, f, OWNER_STATE, price, running)
        if is_self_supporting(f):
            fund_facility(island, ctx.defs, ctx.config, f, Payer(ledger.GOV, STATE_FACILITIES))
    else:
        # 売り手は施設の株を持つ者（企業の施設は企業。回7）
        seller = owner_entity(f)
        funds.pay(island, payer, seller, price, "nationalization")
        _move_equity(island, entity, seller, ledger.GOV)
        companies.leave(island, f)
        f.owner = OWNER_STATE
        for key in ("closing", "idle_turns", "loss_streak"):
            f.economy.pop(key, None)
    power_fuel.reset_book(ctx.defs, f, island.economy.prices)
    island.log.append(LogEntry("nationalized", {**fac.where(f), "price": price}))


def _owners_ready(island: IslandState, ctx: StageContext, payer: str, equity: int) -> None:
    """資本家階級が出資するとき、暮らしの分を残した預金（owners_spare）で足りない分を一般の層の
    預金から出す人を資本家階級へ移す（FM-58。出資する者を選ぶとき companies.choose_investor が
    founders_room で見込んだ分）。"""
    if payer == household(OWNERS):
        have = owners_spare(island, ctx.defs, ctx.config)
        draw_founders(island, ctx.defs, ctx.config, equity, have)


def spare_and_founders(island: IslandState, ctx: StageContext) -> int:
    """資本家階級が出資・買い取りに出せる額: 暮らしの分を残した預金と、一般の層から移って出す人の
    預金（FM-58）。"""
    defs, config = ctx.defs, ctx.config
    return owners_spare(island, defs, config) + founders_room(island, defs, config)


def check_privatize(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    f = _owned_facility(island, payload, defs)
    if f.owner != OWNER_STATE or "foreclosed" in f.economy:
        raise OrderFailed("reason_not_state_owned", facility=f.kind)
    if is_public_service(defs, f) or not private_allowed(defs, island, f.kind):
        raise OrderFailed("reason_cannot_privatize", facility=f.kind)
    if OWNERS not in island.economy.households:
        raise OrderFailed("reason_cannot_privatize", facility=f.kind)
    # 議会にかける前に、資本家の預金で今の純資産を払えるかを見る（国庫直轄の施設は実行のときに
    # 運転資金を出資するので、値段はそのぶん高くなる。実行のときに見直す）
    price = banks.net_assets(island, f, facility_entity(f.id))
    have = funds.available(island, Payer(household(OWNERS)))
    if have + founders_room(island, defs, None) < price:
        raise OrderFailed("reason_owners_short", amount=price)


def privatize(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """国営の施設を純資産で資産を持つ層に売る。国庫直轄の施設は、先に運転資金を出資して独立採算にする。"""
    f = island.facility_at(payload["x"], payload["y"])
    assert f is not None
    entity = facility_entity(f.id)
    owners = Payer(household(OWNERS))
    if OWNERS not in island.economy.households:
        raise OrderFailed("reason_cannot_privatize", facility=f.kind)
    treasury = f.accounting == ACCOUNTING_TREASURY
    capital = Payer(ledger.GOV, STATE_FACILITIES)
    # 払えないときは、会計を変えて出資する前に断る（断った後に独立採算のまま残さない）
    extra = operating_capital(island, ctx.defs, ctx.config, f, capital) if treasury else 0
    price = banks.net_assets(island, f, entity, extra)
    if spare_and_founders(island, ctx) < price:
        raise OrderFailed("reason_owners_short", amount=price)
    if treasury:
        f.accounting = ACCOUNTING_SELF
        fund_facility(island, ctx.defs, ctx.config, f, capital)
    price = banks.net_assets(island, f, entity)
    if spare_and_founders(island, ctx) < price:
        raise OrderFailed("reason_owners_short", amount=price)
    # 資本家階級の預金で足りない分は、一般の層の預金から出す人が資本家階級へ移って払う（FM-58）
    draw_founders(island, ctx.defs, ctx.config, price, owners_spare(island, ctx.defs, ctx.config))
    funds.pay(island, owners, ledger.GOV, price, "privatization")
    _move_equity(island, entity, ledger.GOV, household(OWNERS))
    f.owner = OWNER_PRIVATE
    f.ext.pop(fac.PAUSED, None)  # 国の休止は、民営にすると終わる（FM-102）
    power_fuel.reset_book(ctx.defs, f, island.economy.prices)
    island.log.append(LogEntry("privatized", {**fac.where(f), "price": price}))


def _firm_of_order(island: IslandState, payload: dict[str, Any], owner: str) -> dict[str, Any]:
    rec = companies.record(island, payload["firm"])
    if rec is None:
        raise OrderFailed("reason_no_firm")
    if rec[companies.OWNER] != owner:
        reason = "reason_firm_not_private" if owner == OWNER_PRIVATE else "reason_firm_not_state"
        raise OrderFailed(reason)
    return rec


def _working_members(island: IslandState, number: int) -> list[Facility]:
    return [
        f for f in companies.members(island, number) if f.built and "foreclosed" not in f.economy
    ]


def check_nationalize_firm(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    _firm_of_order(island, payload, OWNER_PRIVATE)
    working = _working_members(island, payload["firm"])
    if not working:
        raise OrderFailed("reason_firm_empty")
    price = _firm_price(island, payload["firm"], working)
    if funds.available(island, Payer(ledger.GOV)) < price:
        raise OrderFailed("reason_treasury_short", amount=price)


def _firm_price(island: IslandState, number: int, working: list[Facility]) -> int:
    """企業の国有化の値段: 企業の預金（未払いの税を引く）と、動いている施設の純資産の和。上場企業は
    直近の月々の値段の平均で数えた時価総額（設計書 16 SM-22）。企業が持つほかの企業の株は国が
    買わず、企業が消えるときに株主に渡るので（SM-17）、時価総額からその値打ちを引く。"""
    listed = stocks.average_cap(island, number)
    if listed is not None:
        return max(0, listed - companies.stake_values(island).get(number, 0))
    name = companies.entity(number)
    owed = arrears.total(island, name, arrears.TAX_ARREARS)
    cash = ledger.money(island, name)
    return max(0, cash - owed) + sum(
        banks.net_assets(island, f, facility_entity(f.id)) for f in working
    )


def nationalize_firm(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """民営の企業を丸ごと純資産で政府が買い取る（回7）。値段は企業の預金（未払いの税を引く）と、
    動いている施設の純資産の和（上場企業は平均の時価総額。_firm_price）で、株主に株数の割合で払う
    （株主の名簿。SM-01）。施設は国営になって
    業種の国営企業に入り、企業の預金は政府に入る。工事中の施設は株主に返し（株数の割合）、差し押さえ
    中の施設の残りの受け取りは政府に移す。"""
    number = payload["firm"]
    name = companies.entity(number)
    working = _working_members(island, number)
    price = _firm_price(island, number, working)
    payer = Payer(ledger.GOV)
    # 政府が前から持つ株の分は払わない（自分への支払いを国庫の支出に数えない。段 2 の政府の持ち株）
    pieces = [
        (holder, piece)
        for holder, piece in shares.distribute(island, number, price, ctx.turn)
        if holder != ledger.GOV
    ]
    if funds.available(island, payer) < sum(piece for _, piece in pieces):
        raise OrderFailed("reason_treasury_short", amount=price)
    holders = companies.shareholders(island, number)
    title = companies.display_name(island, ctx.defs, number)
    for holder, piece in pieces:
        funds.pay(island, payer, holder, piece, "nationalization")
    arrears.write_off(island, name)
    ledger.pay(island, name, ledger.GOV, ledger.money(island, name), "nationalization")
    # 企業が持つほかの企業の株は国が買わず、株主に株数の割合で渡す（SM-17。値段から引いてある）
    shares.pass_on(island, number, ctx.turn)
    for holder in sorted(holders):
        value = ledger.balance(island, ledger.account(holder, ledger.EQUITY, name))
        if value > 0:
            ledger.cancel(island, holder, ledger.EQUITY, name, value, "equity_transfer")
    for f in companies.members(island, number):
        entity = facility_entity(f.id)
        seized = f.economy.get("foreclosed")
        if isinstance(seized, dict) and seized.get("owner") == name:
            seized["owner"] = ledger.GOV
        if f.id in {w.id for w in working}:
            _move_equity(island, entity, name, ledger.GOV)
            companies.leave(island, f)
            f.owner = OWNER_STATE
            power_fuel.reset_book(ctx.defs, f, island.economy.prices)
            for key in ("closing", "idle_turns", "loss_streak"):
                f.economy.pop(key, None)
            f.economy[companies.FIRM] = companies.state_firm(island, ctx.defs, f.kind, ctx.turn)
        else:  # 工事中の施設の株は、企業の株主に株数の割合で返す
            held = ledger.balance(island, ledger.account(name, ledger.EQUITY, entity))
            for holder, piece in shares.split(held, holders, ctx.turn) if held > 0 else []:
                if piece > 0:
                    ledger.transfer(
                        island, ledger.EQUITY, entity, name, holder, piece, "equity_transfer"
                    )
            companies.leave(island, f)
    for f in island.facilities:  # 企業の外の施設の差し押さえの残り（倒産した施設）も政府へ
        seized = f.economy.get("foreclosed")
        if isinstance(seized, dict) and seized.get("owner") == name:
            seized["owner"] = ledger.GOV
    del island.economy.firms[str(number)]
    # 企業の番号はなくなり、施設は業種の国営企業に入る。どこに入ったかを書く（試し遊びでは、前の
    # 番号で民営化しようとして「その番号の企業はありません」となった）
    joined = sorted({f.economy[companies.FIRM] for f in working})
    into = gettext("・").join(
        gettext("{name}（企業 {number}）").format(
            name=companies.display_name(island, ctx.defs, n), number=n
        )
        for n in joined
    )
    island.log.append(
        LogEntry(
            "firm_nationalized_into",
            {"firm": title, "count": len(working), "price": price, "into": into},
        )
    )


def check_privatize_firm(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    _firm_of_order(island, payload, OWNER_STATE)
    sold = [f for f in _working_members(island, payload["firm"]) if _can_privatize(island, defs, f)]
    if not sold or OWNERS not in island.economy.households:
        raise OrderFailed("reason_firm_cannot_privatize")
    # 議会にかける前に、資本家の預金で今の純資産を払えるかを見る（実行のときに見直す）
    price = sum(banks.net_assets(island, f, facility_entity(f.id)) for f in sold)
    if funds.available(island, Payer(household(OWNERS))) < price:
        raise OrderFailed("reason_owners_short", amount=price)


def _can_privatize(island: IslandState, defs: Defs, f: Facility) -> bool:
    if defs.facilities[f.kind].get("category") == "finance":
        return False
    return not is_public_service(defs, f) and private_allowed(defs, island, f.kind)


def privatize_firm(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """国営企業を丸ごと純資産で資本家階級に売る（回7）。売れる施設（公務員の施設と、体制が民営を
    許さない施設を除く）がみな1つの新しい民営の企業に入る。国庫直轄の施設は、先に運転資金を出資して
    独立採算にする。"""
    number = payload["firm"]
    title = companies.display_name(island, ctx.defs, number)
    sold = [f for f in _working_members(island, number) if _can_privatize(island, ctx.defs, f)]
    owners = Payer(household(OWNERS))
    if OWNERS not in island.economy.households:
        raise OrderFailed("reason_firm_cannot_privatize")
    capital = Payer(ledger.GOV, STATE_FACILITIES)
    treasury = [f for f in sold if f.accounting == ACCOUNTING_TREASURY]
    # 払えないときは、会計を変えて出資する前に断る（出資する額は手元の残りに合わせて順に見積もる）
    extra: dict[int, int] = {}
    left = funds.available(island, capital)
    for f in treasury:
        extra[f.id] = min(left, operating_capital(island, ctx.defs, ctx.config, f, capital))
        left -= extra[f.id]
    price = sum(
        banks.net_assets(island, f, facility_entity(f.id), extra.get(f.id, 0)) for f in sold
    )
    if owners_spare(island, ctx.defs, ctx.config) < price:  # 暮らしの分を残す
        raise OrderFailed("reason_owners_short", amount=price)
    for f in treasury:
        f.accounting = ACCOUNTING_SELF
        fund_facility(island, ctx.defs, ctx.config, f, capital)
    price = sum(banks.net_assets(island, f, facility_entity(f.id)) for f in sold)
    if owners_spare(island, ctx.defs, ctx.config) < price:  # 暮らしの分を残す
        raise OrderFailed("reason_owners_short", amount=price)
    funds.pay(island, owners, ledger.GOV, price, "privatization")
    firm = companies.new_firm(island, OWNER_PRIVATE, ctx.turn)
    for f in sold:
        _move_equity(island, facility_entity(f.id), ledger.GOV, household(OWNERS))
        f.owner = OWNER_PRIVATE
        f.ext.pop(fac.PAUSED, None)  # 国の休止は、民営にすると終わる（FM-102）
        power_fuel.reset_book(ctx.defs, f, island.economy.prices)
        companies.leave(island, f)
        companies.join(island, f, firm, ctx.config.get("stocks.par"))
    island.log.append(
        LogEntry(
            "firm_privatized",
            {"firm": title, "count": len(sold), "price": price},
        )
    )


# --- 命令: 小売りの政策（回7） -----------------------------------------------------------


def check_retail_policy(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    if payload.get("approve") and retail.application(island) is None:
        raise OrderFailed("reason_no_store_application")


def set_retail_policy(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """大きな店（百貨店）の出店の規制を決める。approve で、出ている申請を許す（次の参入で建つ）。"""
    if "large_store" in payload:
        island.policy.large_store = payload["large_store"]
        policy = f"large_store_{payload['large_store']}"
        island.log.append(LogEntry("retail_policy_set", {"policy": policy}))
    found = retail.application(island)
    if payload.get("approve"):
        if found is None:
            raise OrderFailed("reason_no_store_application")
        found["approved"] = True
        island.log.append(LogEntry("store_approved", {}))
    elif found is not None and island.policy.large_store != retail.PERMIT:
        island.economy.finance.pop(retail.APPLICATION)  # 許可制をやめたら申請は要らない


def _move_equity(island: IslandState, entity: str, source: str, target: str) -> None:
    value = ledger.balance(island, ledger.account(source, ledger.EQUITY, entity))
    if value > 0:
        ledger.transfer(island, ledger.EQUITY, entity, source, target, value, "equity_transfer")


# --- 命令: 補助金 -------------------------------------------------------------------

SUBSIDY_KINDS = ("production", "capital", "bailout")


def check_subsidy(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    kind = payload["kind"]
    if kind not in SUBSIDY_KINDS:
        raise OrderFailed("reason_invalid_payload")
    has_good = payload.get("good") is not None
    has_tile = payload.get("x") is not None and payload.get("y") is not None
    if has_good and payload["good"] not in defs.goods:
        raise OrderFailed("reason_unknown_good")
    # 何が足りないかを書く（試し遊びでは「命令の内容が不正です」だけで分からなかった）
    if kind == "capital" and not has_good:
        raise OrderFailed("reason_subsidy_needs_good")
    if kind == "bailout" and not has_tile:
        raise OrderFailed("reason_subsidy_needs_tile")
    if kind == "production" and not (has_good or has_tile):
        raise OrderFailed("reason_subsidy_needs_good_or_tile")
    if has_tile and not island.in_bounds(payload["x"], payload["y"]):
        raise OrderFailed("reason_out_of_bounds")


def set_subsidy(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """補助金を決める（率は %、期間はターン）。率 0 で同じ対象の補助金をやめる。"""
    kind = payload["kind"]
    target = {k: payload[k] for k in ("good", "x", "y") if payload.get(k) is not None}
    keep = [
        s
        for s in island.policy.subsidies
        if not (s["kind"] == kind and {k: s.get(k) for k in target} == target)
    ]
    rate = to_basis(payload["rate"] / 100)
    if rate > 0:
        keep.append(
            {"kind": kind, **target, "rate": rate, "until": ctx.turn + payload["turns"] - 1}
        )
    island.policy.subsidies = keep
    args = {"subsidy": f"subsidy_{kind}", "rate": payload["rate"], "turns": payload["turns"]}
    where = "good" if "good" in target else "tile"
    action = "set" if rate > 0 else "cleared"
    island.log.append(LogEntry(f"subsidy_{action}_{where}", {**args, **target}))


def register(registry: Registry) -> None:
    registry.add_stage(EntryExit())
    registry.add_formula("entry_return", entry_return)
    registry.add_order(OrderHandler("set_zone", execute=set_zone, check=check_set_zone))
    registry.add_order(OrderHandler("nationalize", execute=nationalize, check=check_nationalize))
    registry.add_order(OrderHandler("privatize", execute=privatize, check=check_privatize))
    registry.add_order(
        OrderHandler("nationalize_firm", execute=nationalize_firm, check=check_nationalize_firm)
    )
    registry.add_order(
        OrderHandler("privatize_firm", execute=privatize_firm, check=check_privatize_firm)
    )
    registry.add_order(OrderHandler("set_subsidy", execute=set_subsidy, check=check_subsidy))
    registry.add_order(
        OrderHandler("set_retail_policy", execute=set_retail_policy, check=check_retail_policy)
    )


def _own_supply(defs: Defs, f: Facility, probe: Facility) -> dict[str, float]:
    """施設 f が作り方を probe に替えたときに、島の市場に 1ターンに来る量が変わる分（財 → 1000 分の
    1）。今売りに出している量は売れ行きの見込み（economy["expected"]）で、替えた後は probe の全力の
    産出に、今の全力の産出に対する見込みの割合を掛けた量で見る（人手や設備で全力で動けない畑は、
    替えた後も同じ割合）。"""
    now = fac.outputs_of(defs, fac.steady(f))
    expected = f.economy.get("expected", {})
    full = sum(now.values())
    sold = sum(expected.get(g, 0) for g in now)
    ratio = min(1.0, sold / full) if full > 0 else 0.0
    change: dict[str, float] = {g: -float(expected.get(g, 0)) for g in now}
    for g, qty in fac.outputs_of(defs, probe).items():
        change[g] = change.get(g, 0.0) + qty * ratio
    return change


def _sole_food(island: IslandState, defs: Defs, f: Facility) -> set[str]:
    """施設 f だけが島で作っている食べ物（回7。W-20）。島にただ1つの穀物の農場は、ほかの作物に
    替えない（替えると島から穀物が消え、値段が上がっても次の見直しと畑が育つまで戻らない）。"""
    made = {g for g in fac.recipe_of(defs, fac.steady(f))["outputs"] if "food" in defs.goods[g]}
    if not made:
        return set()
    for other in island.facilities:
        if other is f or not other.built or not fac.located(other) or fac.is_paused(other):
            continue
        made -= set(fac.recipe_of(defs, other)["outputs"])
        if not made:
            break
    return made


STAPLE = "grain"  # 主食（国営の農場の見直しが、足りないときに離れない作物）


def state_crop_choices(
    island: IslandState, defs: Defs, config: GameConfig, turn: int
) -> list[tuple[Facility, str]]:
    """標準の計画が国営の農場の作物を替える（施設, 作り方）の並び（ターン turn の命令に足す）。

    市場経済・混合経済の島の国営の農場も、民営の農場と同じ見直し（_recipe_choices。
    firms.recipe_turns ターンごとの変動費の利益、品切れの財、替えたばかりの作物を選ばない）で作物を
    選ぶ（1つの島の 300 ターンの試験。国の綿の農場が服の工場の買う量の 8 倍まで綿を積み、値段が
    初めの 0.23 倍まで落ちても綿を作り続けた。民営の農場なら替えている。掲示板の会議 #825）。
    計画経済の島は計画で決めるので見ない。国営の施設の作り方は命令でしか替わらないので、
    人の国の農場はこの見直しで替わらない（標準の計画の命令だけ）。

    - 主食の守り（片方向）: 島の食べ物が足りないか（food.ratio が 1 未満）、主食が品切れのあいだは、
      主食を作る農場をほかの作物に替えない。採算で主食へ替えるのは止めない（足りないときに主食へ
      戻るのを遅らせない）。
    - 一斉に移らない: 畑を蒔き直している途中か、蒔き直し終えて firms.price_turns ターンたたない
      農場は見直さない（作物の周期に合わせる）。1ターンに替えるのは国営の農場1つまで。民営の
      見直しと同じく、ほかの施設が替えたばかりの作物は選ばない（_switched_into）。"""
    if is_planned(defs, island):
        return []
    ctx = StageContext(
        defs=defs,
        config=config,
        registry=None,  # type: ignore[arg-type]  # 見直しは読むだけで段も命令も使わない
        formulas={},
        turn=turn,
        seed=0,
        stage="autoplan",
        before=None,
    )
    recent = turn - config.get("firms.price_turns")
    ratio = island.stats.get("food.ratio")
    short = (ratio is not None and ratio < 1) or STAPLE in _missing(island.economy.finance)
    for f, choice in EntryExit._recipe_choices(island, ctx, OWNER_STATE, crops_only=True):
        if fac.FIELDS in f.economy or f.ext.get(fac.CROP_READY, -(10**9)) > recent:
            continue
        outputs = defs.facilities[f.kind]["recipes"][choice]["outputs"]
        if short and STAPLE in fac.recipe_of(defs, f)["outputs"] and STAPLE not in outputs:
            continue
        return [(f, choice)]
    return []
