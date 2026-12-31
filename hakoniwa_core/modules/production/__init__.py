"""生産と電力の段。

稼働率 u = min(人手の充足率, 投入財の充足率, 電力の充足率, 技術者で決まる上限, 設備の割合)。
設備の割合（回6）は傷んだ設備で作れる量の上限です（economy/equipment.py）。
産出量 = 基本の産出量 × u × 生産性です（生産性はインフラ・教育・汚染の係数。フェーズ2-3 から。
economy/productivity.py。式は output_rate で差し替えられます）。技術者で決まる上限は
facilities.engineer_cap です。産出物は施設の在庫に入り、市場の段で売られます。

作り方を替えた次のターン（フェーズ3-2。ext["recipe_changed"]）は、稼働率が半分になります。作り方は
国営なら命令「作り方の変更」（change_recipe）で、民営は 12 ターンごとの見直し（modules/firms）で
決め、市場の段で替えます（modules/market の _switch_recipes）。

産業のある施設の産出の倍率（稼働率 × 生産性）は、島×産業の経験の累積に足します（フェーズ3-3。
economy/experience.py）。年の終わり（12 ターンごと）に、その年にあまり動かさなかった産業の累積を
減らし、経験の目立つ産業が薄れたらログで知らせます。

寒冷の島の家計は、電力を climate.yaml の household_power 倍使います。マスの汚染で肥沃度が下がる
のもこの段です（hakoniwa_core/nature.py）。

電力はためておけないので、送電網ごとにその場で板寄せします（hakoniwa_core/market/auction.py）。
施設や住宅のあるマスと、送電網の整備度が定義の grid（既定 30%）以上のマスが送電網で、上下左右に
つながったまとまりが1つの送電網です。
売りは発電所（動ける分、指値は希望価格）、買いは施設と家計（指値は払える電気料金まで。優先順位は
施設の優先順位と、家計は power.household_priority）で、基準の値段は島の前のターンの電気料金です。
値幅の上端でも足りなければ、優先順位の低い所から停電します。
公共料金の上限（命令 set_price_cap）があれば、値幅の上端はそこで止まります。計画経済の島
（フェーズ3-4）は公定価格で値幅 0 にし、発電所は費用に届かなくても売り、足りなければ割当の順位
（重点産業 → ほかの国営施設 → 家計の配給）で分けます（hakoniwa_core/economy/plan.py）。
電気代はその場で払い、家計は消費税も払います。
発電所の操業目標（雇う人数と買う燃料）は、送電網の買いたい量で決めます（式 power_target。
power.staffing が入なら、余裕を足した量を同じ割合で受け持つ式 power_level。MK-57）。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra, ledger, lots, nature, stock, stops
from hakoniwa_core.dates import is_year_end, month_of
from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.kinds import AUTOMATES, ELECTRONICS, OPTIONAL_RECIPES
from hakoniwa_core.economy import (
    STATE_FACILITIES,
    Payer,
    banks,
    books,
    entity_of,
    experience,
    freight,
    funds,
    household,
    is_bank,
    is_contractor,
    is_on_sale,
    is_public_service,
    is_self_supporting,
    is_shut,
    is_stopped,
    needs,
    payer_of,
    power_fuel,
    productivity,
    recycling,
    retail,
    stocks,
)
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.dismissal import HELD
from hakoniwa_core.economy.prices import input_limit, production_subsidy_rate, subsidized_floor
from hakoniwa_core.economy.start import fund_resume
from hakoniwa_core.economy.stats import inflation
from hakoniwa_core.geo import components, distance, neighbors4, shortest_path, within
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules.infrastructure import contracts
from hakoniwa_core.modules.market import SOLD_OUT, curve_cost, elastic_orders, retail_keep
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import (
    OWNER_STATE,
    Facility,
    IslandState,
    LogEntry,
    MarketRecord,
    TradeRecord,
)
from hakoniwa_core.state.model import PRICE_CARRY, PRICE_TRADE
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.trade import staff
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import (
    BASIS,
    QUANTITY_SCALE,
    from_milli,
    money_of,
    part,
    qty_for,
    round_money,
    to_basis,
    to_milli,
    unit_price,
)

# 原料を買えなかったわけ（economy["short"]）ごとの施設の status: 売りに出ている量が足りない、
# 指値（採算の合う値段）より高い、取り置けるお金が足りない
# 理由の名前は表（hakoniwa_core/stops.py）の定数で書き、ここで文字を直書きしない（W-34）
SHORT_STATUS = {"supply": stops.INPUT, "price": stops.INPUT_PRICE, "funds": stops.FUNDS}

# 国が休止にできる施設の分け（facilities.yaml の category。FM-102）。住宅・記念碑・銀行・店と
# サービス・運ぶ仕事・土木業者・商社・軍の施設は入らない
PAUSABLE = frozenset({"primary", "industry", "power", "admin", "security", "education", "health"})


@dataclass
class _Run:
    """このターンの1つの施設の動き。"""

    f: Facility
    recipe: Any
    rate: int  # 電力を除いた稼働率
    cause: str  # rate を下げている理由


@dataclass
class _Buyer:
    """電力の買い手（施設か、送電網の中の家計の層）。"""

    name: str
    payer: Payer
    need: int
    run: _Run | None = None
    layer: str | None = None
    tax: int = 0
    reserved: int = 0
    # 家計の段の注文（LB-47）で、予算の縛りのない値段の曲線（量, 指値）。払えない量を数える（UI-89）
    curve: list[tuple[int, int]] | None = None
    # 使えるお金で縛る前の取り置きの額（税込み）。LB-50 の統計（残したために削った額）に使う
    wanted: int = 0


def output_rate(island: IslandState, f: Facility, rate: int, ctx: StageContext) -> int:
    """産出の倍率（1000 分の 1）: 稼働率 × 生産性（インフラ・教育・汚染の係数。
    この段の初めに economy/productivity.py で計算し直したもの）。"""
    return fac.scale(rate, fac.productivity_of(f))


def power_target(demand: int, capacity: int, ctx: StageContext) -> int:
    """発電所の操業目標（1000 分の 1）: 送電網の買いたい量 ÷ 送電網の発電所が全力で出せる量に、
    market.target_step の余裕を足したもの。電力は在庫を持てないので、需要に合わせて人を雇う。
    """
    step = round_money(ctx.config.get("market.target_step") * fac.FULL + 0.5)
    return min(fac.FULL, fac.ratio(demand, capacity) + step)


def power_level(demand: int, plants: list[tuple[int, int]], ctx: StageContext) -> int:
    """発電所の操業目標（1000 分の 1）の、余裕を決めて雇う形（MK-57。power.staffing）: 送電網の
    買いたい量に余裕 power.staffing.reserve を足した量を、どの発電所も同じ割合で受け持つ。

    plants は (次のターンに全力で出せる量の見込み, 設備の割合)。水力の見込みは、次の月の川の水で
    決まる（nature.next_month_output）。設備の割合がその割合より低い発電所は設備の割合まで
    動き、足りない分をほかの発電所が受け持つ（傷みは 1 回だけ数える）。どれも設備の割合まで動いて
    足りなければ全力。買いたい量が少なくても market.target_step は残す（目標 0 の施設は閉じる）。"""
    need = demand + round_money(demand * ctx.config.get("power.staffing.reserve"))
    left = sum(out for out, _ in plants)
    for out, cap in sorted(plants, key=lambda plant: plant[1]):
        if need * fac.FULL <= left * cap:
            break
        need -= fac.scale(out, cap)
        left -= out
    if left <= 0:
        return fac.FULL
    step = round_money(ctx.config.get("market.target_step") * fac.FULL + 0.5)
    return min(fac.FULL, max(step, -(-need * fac.FULL // left)))


def reaches_power(
    island: IslandState, defs: Defs, config: Any, kind: str, x: int, y: int
) -> bool | None:
    """(x, y) に建てる kind の施設が、発電所（建っているもの）のある送電網につながるか。電力を
    使わない施設は None。建てる命令の確かめで知らせる（試し遊びでは、造船所が完成の翌ターンに
    「送電網につながっていない」で止まった）。送電網の数え方は Production._grids と同じ。"""
    power = config.get("power.good")
    if not any(r["inputs"].get(power) for r in defs.facilities[kind]["recipes"].values()):
        return None
    nodes = {(f.x, f.y) for f in island.facilities if fac.on_map(f)} | {(x, y)}
    nodes |= {(t.x, t.y) for t in island.tiles if t.infra and infra.carries_power(defs, t)}
    plants = {
        (f.x, f.y)
        for f in island.facilities
        if f.built and fac.located(f) and fac.recipe_of(defs, f)["outputs"].get(power)
    }
    group = next(g for g in components(island, nodes) if (x, y) in g)
    return bool(plants & set(group))


def _kept_on_grid(done: int, avail: int, wanted: int, keep: int) -> int:
    """LB-50 の統計（power.owners_keep_food）の 1 つの送電網の分: 資本家階級が食べ物の額 keep を
    残したために、この網の電気の注文の取り置きから削った額。avail はこの網の注文の直前の使えるお金、
    wanted は使えるお金で縛る前の取り置きの額、done は前の網までに削った額。

    残したときに取り置く額 min(wanted, max(0, avail − keep)) と、残さなかったとき（前の網で削った
    分もそこで使っていたとき）に取り置けた額 min(wanted, max(0, avail − done)) の差（0 未満は 0）。
    網の間で使い残した取り置きは戻るので、初めの使えるお金と網の注文の合計で数えると、どの網でも
    削っていないのに削ったと数えた（ネオンの確かめ #9595）。送電網が 1 つなら前の数え方
    min(D, A) − min(D, max(0, A − K)) と同じで、網を足し上げても keep を超えない（BK-58 の
    loans.pledge_food_kept の already と同じ持ち回り）。"""
    paid = min(wanted, max(0, avail - keep))
    could = min(wanted, max(0, avail - done))
    return max(0, could - paid)


def _wired(
    island: IslandState, defs: Defs, power: str
) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    """送電網のマス（施設のマスと、電力を通すマス）と、そのうちの発電所のマス（建っているもの。
    止まっていても数える）。"""
    nodes = {(f.x, f.y) for f in island.facilities if fac.on_map(f)}
    nodes |= {(t.x, t.y) for t in island.tiles if t.infra and infra.carries_power(defs, t)}
    plants = {
        (f.x, f.y)
        for f in island.facilities
        if f.built and fac.located(f) and fac.recipe_of(defs, f)["outputs"].get(power)
    }
    return nodes, plants


def hookup_line(
    island: IslandState, defs: Defs, config: Any, x: int, y: int
) -> list[tuple[int, int]] | None:
    """(x, y) を、発電所（建っているもの。止まっていても数える）のある送電網へつなぐ一番短い
    送電線のうち、新しく引くマス（FM-84）。もうつながっていれば []。島に発電所のある送電網がないか、
    陸づたいに届かなければ None。施設のマスと電力を通すマスは引かなくてよいので含めない。送電網の
    数え方は Production._grids と同じ。"""
    nodes, plants = _wired(island, defs, config.get("power.good"))
    powered: set[tuple[int, int]] = set()
    for group in components(island, nodes | {(x, y)}):
        if plants.intersection(group):
            powered.update(group)
    if (x, y) in powered:
        return []
    if not powered:
        return None
    path = shortest_path(
        island, powered, (x, y), lambda p: fac.is_land(defs, island.tile(*p).terrain)
    )
    if path is None:
        return None
    return [p for p in path if p != (x, y) and p not in nodes]


def hookup_lengths(island: IslandState, defs: Defs, config: Any) -> dict[tuple[int, int], int]:
    """マスごとの、hookup_line で新しく引くマスの数（もうつながっていれば 0）。どのマスへの道も
    同じ広がり方で決まるので、1 回の広げで全部のマスの分が出る（FM-100。建てる場所を比べるとき）。
    つなげないマスと、島に発電所のある送電網がないときのマスは入らない。"""
    nodes, plants = _wired(island, defs, config.get("power.good"))
    powered = [p for g in components(island, nodes) if plants.intersection(g) for p in g]
    lengths = dict.fromkeys(powered, 0)
    # laid: そのマスまでの道で新しく引くマスの数（そのマスも含む）
    laid = dict.fromkeys(powered, 0)
    queue = deque(sorted(powered, key=lambda p: (p[1], p[0])))
    while queue:
        cur = queue.popleft()
        for n in neighbors4(island, cur):
            if n in lengths:
                continue
            lengths[n] = laid[cur]
            if fac.is_land(defs, island.tile(*n).terrain):  # 海の上のマスは、着く先にだけなる
                laid[n] = laid[cur] + (n not in nodes)
                queue.append(n)
    return lengths


def waiting_lines(
    island: IslandState, defs: Defs, config: Any, queued: set[tuple[int, int]]
) -> set[tuple[int, int]]:
    """工事の列に並ぶ送電線のマス queued のうち、電線がつながらずに動けない施設（建った物と工事中の
    物）へ届く一番短い道にあるマス（IN-47・W-357）。

    電力を使う施設は発電所（建っているもの。止まっていても数える）のある送電網へ、発電所は首都の
    送電網へ、並んだマスともうつながっているマスだけを通って届く道を見る。並んだ工事を全部しても
    届かない施設の線は、先にしても動けないので入れない。送電網の数え方は Production._grids と
    同じで、町の中の店（回7）は町のマスで見る（unplugged_users と同じ）。"""
    if not queued:
        return set()
    power = config.get("power.good")
    grid_of = Production._grids(island, defs)
    home = grid_of.get((island.capital_x, island.capital_y))
    plants: set[int] = set()
    # （施設のマス, 発電所か）。同じ町の店は 1 度だけ見る
    sites: dict[tuple[tuple[int, int], bool], None] = {}
    for f in island.facilities:
        pos = fac.position(f)
        if not fac.located(f) or pos not in grid_of:
            continue
        recipe = fac.recipe_of(defs, f)
        makes = bool(recipe["outputs"].get(power))
        if makes and f.built:
            plants.add(grid_of[pos])
        if makes or recipe["inputs"].get(power):
            sites[(pos, makes)] = None
    lines: set[tuple[int, int]] = set()
    for pos, makes in sites:
        if grid_of[pos] == home if makes else grid_of[pos] in plants:
            continue
        goal = [p for p, g in grid_of.items() if (g == home if makes else g in plants)]
        path = shortest_path(island, goal, pos, lambda p: p in queued or p in grid_of)
        lines.update(p for p in path or () if p in queued)
    return lines


def unplugged_users(island: IslandState, defs: Defs, power: str) -> set[int]:
    """電力を使う建った施設のうち、発電所（止まっているものも数える）のない送電網にある施設の番号
    （Production._unplugged と同じ数え方）。"""
    grid_of = Production._grids(island, defs)
    powered = set()
    users = []
    for f in island.facilities:
        if not f.built or not fac.located(f):
            continue
        recipe = fac.recipe_of(defs, f)
        if recipe["outputs"].get(power):
            powered.add(grid_of[(f.x, f.y)])
        elif recipe["inputs"].get(power):
            users.append(f)
    # 町の中の店（回7）は、町のマスの送電網で見る
    return {f.id for f in users if grid_of.get(fac.position(f)) not in powered}


def powered_tiles(island: IslandState, defs: Defs, power: str) -> set[tuple[int, int]]:
    """発電所（建っているもの。止まっていても数える）のある送電網のマス（FM-84。店の入る町を選ぶ）。
    送電網の数え方は Production._grids と同じ。"""
    grid_of = Production._grids(island, defs)
    powered = {
        grid_of[(f.x, f.y)]
        for f in island.facilities
        if f.built and fac.located(f) and fac.recipe_of(defs, f)["outputs"].get(power)
    }
    return {pos for pos, grid in grid_of.items() if grid in powered}


class Production(IslandStage):
    name = "production"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        defs, config = ctx.defs, ctx.config
        power = config.get("power.good")
        for f in island.facilities:
            self._fall_back(island, f, ctx)
        for f in island.facilities:  # このターンに売りに出した量と売れた量（電力とこの後の市場）
            power_fuel.reconcile_book(defs, f, island.economy.prices, ctx.turn)
            f.economy.pop("sales", None)
            f.economy.pop("late_sales", None)
            f.economy.pop(SOLD_OUT, None)
            fac.step_fields(defs, f, ctx.turn)  # 畑の作付けを進める（回3）
            fac.fit_fields(defs, f, power)  # 肥料の届かない前の作物の畑は肥料なしで（回7）
            nature.start_flow(island, defs, f, month_of(ctx.turn))  # その月の川の水と湖（W-154）
            productivity.update(island, defs, config, f)
        runs = [
            self._prepare(island, f, ctx, power)
            for f in island.facilities
            if self._operates(f, ctx)
        ]
        unsold: dict[int, str] = {}  # 買い手がいたのに売れなかった発電所の番号 → 理由
        short: dict[int, str] = {}  # 電力を要る分だけ買えなかった施設の番号 → わけ（SHORT_STATUS）
        served = self._power_market(island, runs, ctx, power, unsold, short)
        unplugged: set[int] | None = None
        produced: dict[str, int] = {}
        # 施設が使った投入財（電力を除く。産業の鎖の画面。フェーズ3-2）
        used_up: dict[str, int] = {}
        # 鉄くずと都市鉱山（FM-88）: 電子機器を使う作り方で使い終えた電子機器と、回収業者が集めた量
        recycle = recycling.enabled(config)
        spent_electronics = 0
        worked: dict[int, int] = {}  # 施設の番号 → このターンの稼働率（湖から使った水。W-154）
        made_now: dict[tuple[int, str], int] = {}  # 作って在庫に入れた量（MK-71）
        island.scratch[stock.MADE_NOW] = made_now
        for run in runs:
            f, rate, cause = run.f, run.rate, run.cause
            burned: dict[str, int] = {}  # 自家発電で燃やす、自分の作った燃料（FM-106）
            if f.id in served and served[f.id] < rate:
                rate, burned = power_fuel.own_power(
                    defs, config, run.recipe, rate, served[f.id], power
                )
                if rate >= run.rate:
                    pass  # 自家発電で動くつもりの分だけ動けた。止まったわけは電気でなく run.cause
                elif run.recipe["inputs"].get(power):
                    if unplugged is None:
                        unplugged = self._unplugged(island, ctx, power)
                    if f.id in unplugged:
                        cause = stops.NO_GRID
                    else:
                        # 電力が売れ残っているのに買わなかったのは、電気料金が採算に合わないか
                        # お金が足りないため（電力不足ではない。公開世界の島2 で、発電が需要より
                        # 2,000MWh 多いのに鉱山と繊維工場が「電力不足」と出ていた）
                        why = short.get(f.id, "supply")
                        cause = stops.POWER if why == "supply" else f"{SHORT_STATUS[why]}:{power}"
                elif not stops.short_of_inputs(ctx.config, cause):
                    # 発電所は使われる分だけ動くのがふつうなので、止まったときだけ理由にする。
                    # 燃料が足りずに動ける分が少なかったなら、燃料の不足のまま（試し遊びで、石炭の
                    # 切れた火力発電所が「電力需要なし」と出ていた）。電力の買い手がいたのに売れな
                    # かったのは、電気料金が発電所の費用に届かなかったため
                    cause = stops.NONE if rate > 0 else unsold.get(f.id, stops.NO_DEMAND)
            public = is_public_service(defs, f)  # 学校の教材は、買ったときに政府の消費に数える
            # 使い終える電子機器: 自動化（アルミ版の自動化も。MI-70）と電子化の作り方の分。
            # 部品として製品に入る電子機器（軍艦など）は、製品を捨てるときに都市鉱山に入る
            spends = f.recipe in OPTIONAL_RECIPES or AUTOMATES in run.recipe
            for good, need in sorted(run.recipe["inputs"].items()):
                if good != power:
                    power_fuel.consume(defs, f, good, fac.scale(need, rate), ctx.turn)
                    used = stock.take(f.stock, good, fac.scale(need, rate))
                    used_up[good] = used_up.get(good, 0) + used
                    if recycle and good == ELECTRONICS and spends:
                        spent_electronics += used
                    if not public:
                        books.stock_moved(island, f.id, good, -used)
            out_rate = ctx.formula("output_rate")(island, f, rate, ctx)
            industry = run.recipe.get("industry")
            if industry:
                # 部品と組み立てに分かれた産業は、施設ごとの割合を足して 1 台分（回7 後半）
                factor = run.recipe.get("experience_share", 1)
                experience.add(island, industry, round(out_rate * factor))
            for good, qty in sorted(run.recipe["outputs"].items()):
                amount = max(0, fac.scale(qty, out_rate) - burned.get(good, 0))
                # 生産の統計は働いた分（作りかけを含む。計画の達成率と実質の生産がならされる）
                produced[good] = produced.get(good, 0) + amount
                if recycle and recycling.is_yard(defs, f):
                    recycling.collect(island, good, amount)  # 集めた分を都市鉱山から引く
                if good != power:
                    # 1 つずつ数える財は作りかけを持ち越し、仕上がった 1 単位ずつ在庫に入れる
                    # （MK-52）
                    amount = lots.finish(f, good, amount, lots.lot_of(config, defs.goods, good))
                    stock.add(f.stock, good, amount, ctx.turn, defs.goods)
                    made_now[f.id, good] = made_now.get((f.id, good), 0) + amount
                    books.stock_moved(island, f.id, good, amount)
            self._update_status(island, f, rate, cause, sorted(run.recipe["outputs"]), power, defs)
            worked[f.id] = rate
        if spent_electronics > 0:
            recycling.discard(island, config, {ELECTRONICS: spent_electronics})
        for f in island.facilities:  # 動かなかった水力発電所の湖にも水は流れ込む（W-154）
            if nature.FLOW in f.ext:
                nature.end_flow(defs, f, worked.get(f.id, 0))
        for good, amount in sorted(produced.items()):
            island.stats[f"production.{good}"] = from_milli(amount)
        for good, amount in sorted(used_up.items()):
            if amount > 0:
                island.stats[f"use.{good}"] = from_milli(amount)
        self._spread_pollution(island, ctx)
        nature.wear_fertility(island, config)
        self._experience(island, ctx)

    @staticmethod
    def _experience(island: IslandState, ctx: StageContext) -> None:
        """経験の統計（産業ごとの累積。標準の施設が全力で動いたターン数）と、年の終わりの見直し。"""
        if is_year_end(ctx.turn):
            notable = ctx.config.get("experience.base_turns") * experience.FULL
            before = {k: v[0] for k, v in experience.table(island).items()}
            for industry in experience.close_year(island, ctx.config):
                if before.get(industry, 0) >= notable:
                    island.log.append(LogEntry("experience_faded", {"industry": industry}))
        for industry, (amount, _) in sorted(experience.table(island).items()):
            island.stats[f"experience.{industry}"] = from_milli(amount)

    @staticmethod
    def _fall_back(island: IslandState, f: Facility, ctx: StageContext) -> None:
        """電子機器を使う作り方（automated・digital・アルミ版の自動化。MI-43・MI-70）で、電子機器が
        手元にないまま automation.grace_turns ターンたったら、基本の作り方に戻す。国営は市場の見直し
        で戻らず、人手を減らしたまま電子機器が買えずに止まる。民営の見直しは平均の値段で見るので戻りが
        遅い。戻す先は自動化する前の作り方（作り方の automates。アルミ版の自動化はアルミ版へ）で、
        学校と大学の digital は default。

        猶予の数え始めは、作り方を替えたターンと工事が終わったターンの遅い方。建てた時点で
        この作り方になっている施設は替えた記録がないので、完成したターンから数える（Q.1007）。

        automation.return_when_short が入なら、手元がちょうど 0 かでなく、動けた割合の直近の
        平均で決める（_ran_short。MI-72）。"""
        fdef = ctx.defs.facilities[f.kind]
        recipe = fdef["recipes"].get(f.recipe, {})
        if (f.recipe not in OPTIONAL_RECIPES and AUTOMATES not in recipe) or not f.built:
            f.economy.pop(fac.ELECTRONICS_SEEN, None)
            return
        if fac.is_paused(f):  # 休止の間は電子機器を買わないので、作り方は戻さない（FM-102）
            return
        if ctx.config.get("automation.return_when_short")["enabled"]:
            if not Production._ran_short(f, ctx):
                return
            f.economy.pop(fac.ELECTRONICS_SEEN, None)
        else:
            never = -(10**9)
            started = max(f.ext.get(fac.RECIPE_CHANGED, never), f.ext.get(fac.FINISHED, never))
            if ctx.turn - started < ctx.config.get("automation.grace_turns"):
                return
            if stock.total(f.stock, ELECTRONICS) > 0:
                return
        base = recipe.get(AUTOMATES) or fdef.get("automation", {}).get("from", "default")
        fac.switch_recipe(ctx.defs, f, base if base in fdef["recipes"] else "default", ctx.turn)
        island.log.append(
            LogEntry(
                "recipe_fell_back",
                {
                    "x": f.x,
                    "y": f.y,
                    "facility": ctx.defs.name("facilities", f.kind),
                    "recipe": ctx.defs.recipe_name(f.kind, f.recipe),
                },
            )
        )

    @staticmethod
    def _ran_short(f: Facility, ctx: StageContext) -> bool:
        """電子機器を使う作り方の施設 f を、電子機器が足りないので元の作り方に戻すか（MI-72）。

        このターンに手元の電子機器で動ける割合（動くつもりの分に足りれば 1000）を economy の
        ELECTRONICS_SEEN に足し、直近 automation.grace_turns ターンの平均が全力の
        automation.return_when_short.share に届かなければ戻す。手元がちょうど 0 かどうかで見ると、
        使い切れない端数が残った工場が、止まったまま戻らない（公開の世界）。動くつもりのないターンと、
        作り方を替えたばかりでまだ買う番の来ていないターンは数えない。学校と大学は何ターン分も手元に
        持つので、待たずに切れたターンに戻す（授業を止めない）。

        前のターンが電子機器待ちなら、動くつもりの分に足りても、動ける割合をそのまま数える。
        操業目標は、電子機器待ちの間、動けた割合に 1 歩足した分まで下がる（modules/market の
        operating_target）。何か月も切れた後に全力の 1 割 5 分だけ届いた月を、1 割に下がった目標と
        比べて「足りた」と数えると、平均が跳ねて戻らない（ネオンの見直し #10395）。"""
        settings = ctx.config.get("automation")
        grace = max(1, settings["grace_turns"])
        plan = f.economy.get("input_plan", fac.FULL)
        seen = f.economy.get(fac.ELECTRONICS_SEEN, [])
        if plan > 0 and f.ext.get(fac.RECIPE_CHANGED) != ctx.turn:
            need = fac.recipe_of(ctx.defs, f)["inputs"].get(ELECTRONICS, 0)
            have = fac.ratio(stock.total(f.stock, ELECTRONICS), need)
            keep = max(grace, ctx.config.get("firms.price_turns"))
            enough = have >= plan and stops.short_good(f.status) != ELECTRONICS
            seen = [*seen, fac.FULL if enough else have][-keep:]
            f.economy[fac.ELECTRONICS_SEEN] = seen
        if len(seen) < grace:
            return False
        recent = seen[-1:] if is_public_service(ctx.defs, f) else seen[-grace:]
        return sum(recent) < settings["return_when_short"]["share"] * fac.FULL * len(recent)

    @staticmethod
    def _operates(f: Facility, ctx: StageContext) -> bool:
        return f.built and not fac.is_housing(ctx.config, f) and fac.located(f)

    @staticmethod
    def _prepare(island: IslandState, f: Facility, ctx: StageContext, power: str) -> _Run:
        recipe = fac.recipe_of(ctx.defs, f)
        if fac.is_paused(f):  # 国が休止にしている（FM-102）
            return _Run(f, recipe, 0, stops.PAUSED)
        if fac.is_struck(f, ctx.turn):  # 災害か暴動（フェーズ3-4）で止まっている
            return _Run(
                f, recipe, 0, stops.RIOT if f.ext.get("halt_reason") == stops.RIOT else stops.HALTED
            )
        # 雇いたい分を雇えなかった: 賃金を払うお金が足りなかったか（年の予算の月割りなら項目の名前。
        # LB-45）、人員の枠で止めたか（PL-59）、人がいなかったか
        rate, cause = fac.labor_ratio(ctx.defs, f), Production._labor_cause(f)
        have, short = fac.input_ratio(ctx.defs, f, power)
        cargo, few = staff.wanted(ctx.config, ctx.defs, f), stops.CARGO
        if cargo is None and is_bank(ctx.config, f):
            cargo, few = banks.staff_wanted(island, ctx.config, ctx.defs, f), stops.BUSINESS
        if cargo is None and stocks.is_exchange(ctx.config, f):  # 小さい取引所も少なく雇う
            cargo, few = stocks.staff_wanted(island, ctx.config, ctx.defs, f), stops.TRADING
        if cargo is None and is_contractor(ctx.config, f):
            # 土木業者は受けた工事に合わせて雇う。稼働率は届けた工事 ÷ 全力（W-270）
            cargo, few = contracts.wanted(island, ctx.config, f), stops.ORDERS
            whole = contracts.full(ctx.defs, ctx.config, f)
            done = f.economy.get(contracts.DELIVERED, 0)
            rate = min(rate, done * fac.FULL // whole if whole > 0 else 0)
        if cargo is None and recycling.enabled(ctx.config) and recycling.is_yard(ctx.defs, f):
            # 回収業者は手の届くくず（都市鉱山 × recycling.reach を島の業者で分けた分）までしか
            # 動けない。それで雇う人数を縛ったときだけ、止まったわけを scrap にする（売れ行きや
            # 原料で縛ったときは、ふだんのわけ。FM-88）。縛った人数は、雇用の段で縛った人数
            # （recycling.held_crew）と、この段の手の届く分の人数の少ないほう。雇用の段と生産の段の
            # 間に都市鉱山が増えたり（トラックと重機の廃車）、この段の初めに生産性を計算し直したり
            # して手の届く分がずれても、労働者不足と取り違えない（ネオンの見直し #9589）
            limits = []
            reach = recycling.share(island, ctx.defs, ctx.config, f)
            if reach < fac.FULL:
                rate = min(rate, reach)
                crew = fac.scale(fac.workers_of(ctx.defs, f), reach)
                if crew < fac.labor_demand(ctx.defs, f, ctx.turn, power):
                    limits.append(crew)
            held = recycling.held_crew(island, f)
            if held is not None:
                limits.append(held)
            if limits:
                cargo, few = min(limits), stops.SCRAP
        if cargo is not None and f.workers >= cargo:
            # 港・商社は扱う荷に、小さい銀行は預金と融資に合わせて少なく雇う（定義の人数に足りなく
            # ても労働者不足ではない）
            cause = few
        elif f.workers >= fac.labor_demand(ctx.defs, f, ctx.turn, power):  # 雇いたい分は雇えた
            # 原料のある分しか雇わなかったなら原料、そうでなければ売れ行きに合わせた。前のターン
            # に買うつもりだった原料（economy["input_plan"] の稼働率の分）はそろっているなら、
            # 原料が少ないのは売れ行きに合わせて少なく買ったため
            # 雇う人数は設備の割合までなので、設備が操業目標より傷んでいれば、縛ったのは売れ行きで
            # なく設備（傷んだ発電所が「売れ行きに合わせた」と出ていた。2026-11-13）
            target = f.economy.get("target", fac.FULL)
            planned = have >= f.economy.get("input_plan", fac.FULL + 1)
            cause = (
                (
                    stops.EQUIPMENT
                    if fac.equipment_cap(f) < target
                    and (short is None or fac.equipment_cap(f) <= have)
                    else stops.TARGET
                )
                if short is None or have >= target or planned
                else Production._short(f, short, ctx.defs)
            )
        if short is not None and have < rate:
            rate, cause = have, Production._short(f, short, ctx.defs)
        target = f.economy.get("target", fac.FULL)
        if target < rate and (planning.hoards(island, ctx.defs, f) or f.economy.get(HELD)):
            # 人を抱える国営の施設（W-198）と、解雇の決まりで人を抱える施設（LB-43）は、抱えた人で
            # 操業目標より多く作らない（隠れた失業）
            rate, cause = target, stops.TARGET
        cap = fac.engineer_cap(ctx.config, f)  # 技術者が足りなければ、稼働率の上限が下がる
        if cap < rate:
            rate, cause = cap, stops.ENGINEERS
        worn = fac.equipment_cap(f)  # 設備が傷んだ分は作れない（回6）
        if worn < rate:
            rate, cause = worn, stops.EQUIPMENT
        if f.ext.get(fac.RECIPE_CHANGED) == ctx.turn:  # 作り方を替えたターンは半分（フェーズ3-2）
            half = fac.scale(rate, fac.FULL // 2)
            if half < rate:
                rate, cause = half, stops.RECIPE_CHANGE
        return _Run(f, recipe, rate, cause if rate < fac.FULL else stops.NONE)

    @staticmethod
    def _labor_cause(f: Facility) -> str:
        """雇いたい分を雇えなかったわけ（施設の status）。"""
        short = f.ext.get("short_wages")
        if isinstance(short, str):  # 年の予算の月割りが足りない（項目の名前。LB-45）
            return f"{stops.BUDGET}:{short}"
        if short:
            return stops.WAGES
        if f.ext.get(planning.STAFF_CAPPED):  # 人員の枠（PL-59）
            return stops.STAFF_PLAN
        return stops.WORKERS

    @staticmethod
    def _short(f: Facility, good: str, defs: Defs) -> str:
        """原料 good が足りない理由（施設の status）。前のターンの市場で買えなかったわけ
        （economy["short"]。hakoniwa_core/modules/market の _record_shortages）で決める。
        学校と大学には採算がないので、教材が高くて買えなかったときは public_price にする
        （「採算が合わない」と出ていた）。"""
        budget = f.ext.get(funds.SHORT_MATERIALS)
        if budget and f.economy.get("short", {}).get(good, "supply") == "supply":
            # 品不足でなく、年の予算の月割りが足りず材料の取り置きを削った（LB-45）
            return f"{stops.BUDGET}:{budget}"
        reason = f.economy.get("short", {}).get(good, "supply")
        if reason == "price" and is_public_service(defs, f):
            return f"{stops.PUBLIC_PRICE}:{good}"
        return f"{SHORT_STATUS.get(reason, stops.INPUT)}:{good}"

    # --- 電力 ----------------------------------------------------------------

    def _power_market(
        self,
        island: IslandState,
        runs: list[_Run],
        ctx: StageContext,
        power: str,
        unsold: dict[int, str],
        short: dict[int, str],
    ) -> dict[int, int]:
        """送電網ごとに電力を板寄せし、電力にかかわる施設の稼働率（施設の番号ごと）を返す。

        住宅のマスには、住民が受け取れた電力の割合を ext["power"] に書く。送電網に買い注文が
        あるのに1つも売れなかった発電所は、unsold に理由 power_price（電気料金が発電の費用に
        届かない）を書く。需要がほかの安い発電所で埋まって売れ残った場合もこれになる（買い
        注文が1つもない網では、既定の no_demand のまま）。要る分だけ買えなかった施設は、
        short にわけを書く（_short_power）。
        """
        defs, config = ctx.defs, ctx.config
        grid_of = self._grids(island, defs)
        household_use = config.get("power.household_use")
        climate_power = nature.household_power(defs, island)  # 寒冷の島は多く要る（フェーズ3-2）
        housing = fac.housing_kind(config)
        economy = island.economy
        has_money = island.has_economy
        reference = economy.prices.get(power, 1)
        # 網の連番はつなぎ替えで変わるため、地点が前のターンに属した網の約定価格を持つ。
        previous_grid_prices = economy.ext.get("power_grid_prices", {})
        grid_prices: dict[str, int] = {}
        grid_positions: dict[int, list[tuple[int, int]]] = {}
        for pos, grid in grid_of.items():
            grid_positions.setdefault(grid, []).append(pos)
        width = to_basis(config.get("market.band"))
        cap = island.policy.price_cap.get(power) if has_money else None
        # 計画経済は公定価格で値幅 0 にし、足りなければ割当の順位と配給で分ける（フェーズ3-4）
        fixed = planning.official(island).get(power) if has_money else None
        if fixed and not planning.is_planned(island, defs):
            fixed = None
        if fixed:
            reference, cap = fixed, None
        bounds = (fixed, fixed) if fixed else None
        _, high = bounds or auction.band(reference, width, cap)
        rates_of = freight.facility_rates(island, defs, config) if has_money else {}

        plants: dict[int, list[tuple[_Run, int]]] = {}
        users: dict[int, list[_Run]] = {}
        for run in runs:
            grid = grid_of[fac.position(run.f)]
            if run.recipe["outputs"].get(power, 0):  # 発電所の能力は生産性を掛けた量
                out = fac.scale(run.recipe["outputs"][power], fac.productivity_of(run.f))
                plants.setdefault(grid, []).append((run, out))
            elif run.recipe["inputs"].get(power, 0):
                users.setdefault(grid, []).append(run)
        homes: dict[int, list[tuple[int, int]]] = {}
        for f in island.facilities:
            if f.kind == housing and fac.on_map(f):
                homes.setdefault(grid_of[(f.x, f.y)], []).append((f.x, f.y))
        persons = {n: h["persons"] for n, h in economy.households.items()}
        population = sum(persons.values())
        grids = sorted(set(plants) | set(users) | set(homes))
        home_needs = {
            grid: to_milli(
                sum(island.tile(x, y).population for x, y in homes.get(grid, ()))
                * household_use
                * climate_power
            )
            for grid in grids
        }
        # 家計の段の注文（LB-47）: 計画経済の公定価格の島とお金の経済の前の島は今のまま
        curve = has_money and not fixed and bool(config.get("power.household_curve"))
        layer_needs = {
            layer: sum(n * persons[layer] // population for n in home_needs.values())
            for layer in persons
            if population
        }
        budgets = self._household_budgets(island, ctx) if curve else {}
        # 資本家階級は電気代を、手元のお金から1ターン分の食べ物の額を残して払う（LB-50、
        # power.owners_keep_food。所得は市場の段より後に入る。計画経済の公定価格の島は今のまま）
        keep_food = self._owners_keep_food(island, ctx) if has_money and not fixed else {}
        # LB-50 の統計: 層 → 前の送電網までに食べ物の額を残したために削った額（_kept_on_grid）
        held: dict[str, int] = {}
        band_low, _ = bounds or auction.band(reference, width, cap)
        rates: dict[int, int] = {}
        totals = {"capacity": 0, "demand": 0, "used": 0}
        # 家計が届いた電力（UI-89）: 要る量・届いた量（層ごと）、払えなかった量、売りに出た発電では
        # 足りない量
        notice = {"home": 0, "unaffordable": 0, "short": 0}
        layer_got: dict[str, int] = {}
        volume = value = 0
        for grid in grids:
            buyers: list[_Buyer] = []
            for run in users.get(grid, []):
                need = fac.scale(run.recipe["inputs"][power], run.rate)
                payer = payer_of(defs, config, run.f)
                buyers.append(_Buyer(f"fac:{run.f.id}", payer, need, run=run))
            home_need = home_needs[grid]
            if home_need and population:
                for layer in sorted(persons):
                    need = home_need * persons[layer] // population
                    payer = Payer(household(layer))
                    tax = planning.rate_of(island, config, power)  # 計画経済は小売の値段（PL-60）
                    buyers.append(_Buyer(household(layer), payer, need, layer=layer, tax=tax))
            sellers = plants.get(grid, [])
            sell_orders = []
            for run, out in sellers:
                capacity = fac.scale(out, run.rate)
                if fixed:  # 公定価格で売る（費用に届かなくても）
                    sell_orders.append(Order(capacity))
                    continue
                ask = run.f.economy.get("ask", {}).get(power, reference)
                if has_money:  # 1単位の変動費（燃料の運賃を含む）より安くは売らない（国庫直轄も）
                    wage = run.f.economy.get("wage", 0)
                    rate = rates_of.get(run.f.id, 0)
                    fuel_prices = power_fuel.input_prices(
                        defs, config, run.f, economy.prices, utilization=run.rate
                    )
                    floor = subsidized_floor(
                        island,
                        defs,
                        config,
                        run.f,
                        power,
                        economy.prices,
                        wage,
                        rate,
                        ctx.turn,
                        fuel_prices,
                    )
                    ask = max(ask, floor)
                sell_orders.append(Order(capacity, min(ask, high)))  # 上端より高くては売れない
            buy_orders = []
            # 注文ごとの買い手（buyers の番号）。家計の段の注文は1人が何本も出す
            owners: list[int] = []
            first: list[int] = []  # 買い手ごとの最初の注文の番号
            tiers: list[int] = []
            for i, b in enumerate(buyers):
                first.append(len(buy_orders))
                if curve and b.layer:
                    budget = budgets.get(b.layer, 0) * b.need // max(1, layer_needs[b.layer])
                    keep = keep_food.get(b.layer, 0)
                    avail = funds.available(island, b.payer)
                    for qty, limit in self._household_steps(
                        island, ctx, b, budget, (band_low, high), power, keep
                    ):
                        buy_orders.append(Order(qty, limit, config.get("power.household_priority")))
                        owners.append(i)
                    if keep:
                        done = held.get(b.layer, 0)
                        held[b.layer] = done + _kept_on_grid(done, avail, b.wanted, keep)
                    continue
                qty, limit = b.need, None
                if fixed:
                    limit = fixed
                    if b.layer:
                        tiers.append(planning.HOUSEHOLDS)
                    else:
                        f = b.run.f  # type: ignore[union-attr]
                        prior = planning.is_priority(island, defs, f)
                        tiers.append(planning.PRIORITY if prior else planning.STATE)
                elif has_money:
                    limit = min(high, self._power_limit(island, ctx, b, reference, power))
                if has_money:
                    # 税込みで払える量。1単位の税を切り捨てて足した値段で割ると、取り置く額
                    # （代金にまとめて掛けた税）が使えるお金を超え、ターンが止まった（測りの
                    # open-s2 の t=361 の次）。消費財の _afford と同じく、税を除いたお金で量を決める
                    # LB-50: 資本家階級は食べ物の額を残した残りで払う
                    keep = keep_food.get(b.layer or "", 0)
                    avail = funds.available(island, b.payer)
                    if keep and b.layer:
                        wanted = money_of(limit, qty) + part(money_of(limit, qty), b.tax)
                        done = held.get(b.layer, 0)
                        held[b.layer] = done + _kept_on_grid(done, avail, wanted, keep)
                    money = max(0, avail - keep)
                    money = money * BASIS // (BASIS + b.tax)
                    qty = min(qty, qty_for(money, limit))
                    b.reserved = money_of(limit, qty) + part(money_of(limit, qty), b.tax)
                    funds.commit(island, b.payer, b.reserved)
                priority = (
                    config.get("power.household_priority")
                    if b.layer
                    else fac.priority_of(defs, config, b.run.f)  # type: ignore[union-attr]
                )
                buy_orders.append(Order(qty, limit, priority))
                owners.append(i)
            allocate = None
            if fixed:
                layers = [buyers[o].layer for o in owners]
                allocate = planning.allocator(tiers, layers, persons)
            result = auction.clear(
                buy_orders,
                sell_orders,
                reference,
                width,
                cap,
                bounds=bounds,
                allocate_buys=allocate,
            )
            for x, y in grid_positions[grid]:
                key = f"{x},{y}"
                previous = previous_grid_prices.get(key, reference)
                grid_prices[key] = result.price if result.volume else previous
            for run, _ in sellers:
                if power_fuel.is_thermal(defs, run.f):
                    key = f"{run.f.x},{run.f.y}"
                    run.f.economy["power_previous_price"] = previous_grid_prices.get(key, reference)
                    run.f.economy["power_grid_price"] = grid_prices[key]
            if has_money:
                self._settle(island, ctx, result, buyers, owners, sellers, power)
            got_of = [0] * len(buyers)
            for o, got in zip(owners, result.bought, strict=True):
                got_of[o] += got
            for i, b in enumerate(buyers):
                got = got_of[i]
                if b.run is not None:
                    order = buy_orders[first[i]]
                    rates[b.run.f.id] = fac.scale(b.run.rate, fac.ratio(got, b.need))
                    if got < b.need:
                        short[b.run.f.id] = self._short_power(b, order, got, result, sell_orders)
            for (run, out), sold in zip(sellers, result.sold, strict=True):
                offered = fac.scale(out, run.rate)
                # 全量売れたときは、産出量を整数にした分で元の稼働率を下げない。
                rates[run.f.id] = run.rate if sold == offered else fac.ratio(sold, out)
                if sold <= 0 < offered and result.demand > 0:
                    unsold[run.f.id] = stops.POWER_PRICE
            home_got = sum(got_of[i] for i, b in enumerate(buyers) if b.layer)
            self._note_homes(notice, layer_got, buyers, owners, buy_orders, got_of, result)
            home_rate = fac.ratio(home_got, home_need) if home_need else 0
            for x, y in homes.get(grid, ()):
                tile = island.tile(x, y)
                if tile.population and home_rate:
                    tile.ext["power"] = home_rate
                else:
                    tile.ext.pop("power", None)
            if has_money:
                self._update_asks(island, ctx, sellers, result, power)
                demand = sum(b.need for b in buyers)
                # 燃料が手に入らずに止まっている発電所は数えない（ほかの発電所が多めに動く）。
                # 設備が傷んだ発電所は、傷んだ分を除いて数える（回6）
                # W-271（power.target_skips_halted）: 災害・暴動・攻撃で止まっている発電所も
                # 数えない。前は止まった国営の水力も能力に数え、ほかの発電所が操業目標を上げず
                # 停電が続いた
                skip_halted = bool(ctx.config.get("power").get("target_skips_halted", False))
                # 余裕を決めて雇う（MK-57）。計画経済の公定価格の島は前のまま。入なら、閉鎖の途中と
                # 差し押さえで止まった発電所も数えない（数えると、動かない発電所が受け持つ分だけ
                # ほかの発電所が少なく雇い、閉じ終わるまで 1 年ほど停電が続いた）
                staffed = ctx.config.get("power.staffing.enabled") and not fixed
                # 雇った人は次のターンに働くので、水力は次の月の川の水で出せる量で数える（水が減る
                # 前のターンに、火力が人と燃料をそろえる。前は、減った月に初めて足りないと分かった）
                month = month_of(ctx.turn)
                counted = [
                    (
                        nature.next_month_output(island, defs, run.f, month, rates[run.f.id], o)
                        if staffed
                        else o,
                        fac.equipment_cap(run.f),
                    )
                    for run, o in sellers
                    if not stops.short_of_inputs(ctx.config, run.cause)
                    and run.cause != stops.PAUSED  # 国が休止にしている（FM-102）
                    and not (skip_halted and run.cause in (stops.HALTED, stops.RIOT))
                    and not (staffed and is_stopped(run.f))
                ]
                if staffed:
                    target = ctx.formula("power_level")(demand, counted, ctx)
                else:
                    able = sum(fac.scale(o, cap) for o, cap in counted)
                    target = ctx.formula("power_target")(demand, able, ctx)
                for run, _ in sellers:
                    if "target" in run.f.economy and not is_shut(run.f):
                        run.f.economy["target"] = target
            totals["capacity"] += result.supply
            totals["demand"] += sum(b.need for b in buyers)
            totals["used"] += result.volume
            volume += result.volume
            value += money_of(result.price, result.volume)
        for key, amount in totals.items():
            island.stats[f"power.{key}"] = from_milli(amount)
        self._count_kept_food(island, keep_food, held)
        self._home_stats(island, totals, notice, layer_needs, layer_got)
        if has_money:
            economy.ext["power_grid_prices"] = grid_prices
            price = fixed or (unit_price(value, volume) if volume else reference)
            island.markets.append(
                MarketRecord(
                    power,
                    price,
                    volume,
                    totals["demand"],
                    totals["capacity"],
                    PRICE_TRADE if volume else PRICE_CARRY,
                )
            )
            if volume:
                economy.prices[power] = price
        return rates

    @staticmethod
    def _short_power(
        b: _Buyer, order: Order, got: int, result: auction.Result, sells: list[Order]
    ) -> str:
        """施設が電力を要る分だけ買えなかったわけ（財の市場の _record_shortages と同じ見方）。

        電力が売れ残ったのに、指値が約定価格（売り買いがなければ気配）より安かったか、指値より
        高い売りが残っていたのは price（電気料金が高くて採算が合わない）。注文した分は買えたが、
        お金が足りずに要る分より少なく注文したのは funds。どちらでもなければ supply（発電が
        足りない。電力不足）。発電が全部売れたときは、値段が上がって買い負けても電力不足のまま（国庫直轄の
        施設は指値が今の電気料金なので、停電で値段が上がるといつも買い負ける）。"""
        limit = auction.buy_limit(order, result.high)
        left = [o.limit for o, sold in zip(sells, result.sold, strict=True) if o.quantity > sold]
        cheapest = min((p for p in left if p is not None), default=None)
        if result.volume < result.supply and (
            limit < result.price or (cheapest is not None and limit < cheapest)
        ):
            return "price"
        if got >= order.quantity and order.quantity < b.need:
            return "funds"
        return "supply"

    @staticmethod
    def _owners_keep_food(island: IslandState, ctx: StageContext) -> dict[str, int]:
        """LB-50（2026-12-20、W-238 の残りの 2 回目。power.owners_keep_food）: 入のとき、
        資本家階級が電気代を払う前に手元に残す額（層 → 額）。層の1ターンの食べ物を、市場の段と同じ
        見方（今の値段の値幅の上端、前のターンの市場の段の層の取り分の内で一番安く満たす献立、家計の
        運賃と税を含む）で買う額（市場の段の owners_food_keep。3 版、2026-12-21。2 版は BK-58 と同じ
        households.food_cost で、前のターンの値段の 1.0 倍・量の縛りなしだった）。

        生産の段（電気代）は市場の段（食べ物）より前で、資本家階級の所得（配当・利子・層の間の
        移り）は市場の段より後に入るので、電気代はターンの初めの預金から払う。電気の予算は使う額の
        見込みで決まり（LB-47 の段の注文も、切の時の1本の注文も）、手元のお金に食べ物の額が残るかは
        見ていないので、預金が見込みより少ないと、電気代が食べ物の額まで使ってしまった
        （記録だけの回し w238-owners-why-1220 の入・種 2 の島 26、T210〜213: 初めの 3 ターン分の
        うち電気代が 2.1 ターン分）。働く層は賃金が生産の段の後・市場の段の前に入るので今のまま。
        現実の家計も、お金が足りなければ食べ物を先に取り、電気を削る。"""
        from hakoniwa_core.economy import OWNERS
        from hakoniwa_core.modules.market import owners_food_keep

        if not ctx.config.get("power.owners_keep_food"):
            return {}
        h = island.economy.households.get(OWNERS)
        if h is None or h["persons"] <= 0:
            return {}
        keep = owners_food_keep(island, ctx)
        if keep <= 0:
            return {}
        return {OWNERS: keep}

    @staticmethod
    def _count_kept_food(
        island: IslandState, keep_food: dict[str, int], held: dict[str, int]
    ) -> None:
        """LB-50 の統計 power.owners_keep_food（3 版）: 食べ物の額を残したために、資本家階級の電気の
        注文の取り置きから削った額（送電網ごとに _kept_on_grid で数えた額の和）。電気代を払っても
        食べ物の額が残る預金なら 0。2 版は残す基準の額を毎ターン書いていた（ネオンの見直し #9563 の
        2）。"""
        for layer in keep_food:
            cut = held.get(layer, 0)
            if cut > 0:
                island.stats["power.owners_keep_food"] = cut

    @staticmethod
    def _household_budgets(island: IslandState, ctx: StageContext) -> dict[str, int]:
        """家計の層ごとの電気の予算（消費税込み。LB-47）: 必需品の予算（needs.necessity_budget）×
        power.household_necessity_share。必需品の予算は、市場の段と同じく、使う額から小売りの取り分を
        除いた額で数える（衣料の household.clothing.share と同じ考え方）。

        電気代は食べ物より先に払うので、割合を小さく決めて、食べ物の質を上げるお金と衣料のお金を押し
        のけないようにする。発電の足りない島の電気料金は、家計が予算を使い切る所まで上がる（前は使う
        額の 3 割まで払い、肉や加工食品が買えなくなった。2026-12-30 に直した）。

        使う額が食べ物の額に届かない層（失業手当のない島の失業者など）も同じ割合で買い、電気の予算は
        使う額の 1 割の内に収まる。1 ターンの食べ物の額を先に全部除く形は、その層の電気が 0 になるの
        に、飢える人は減らなかった（設計書 04「電気の買い方」）。"""
        config = ctx.config
        households = island.economy.households
        tax = planning.rate_of(island, config, retail.good_of(config))
        pi = inflation(island.economy)
        share = config.get("power.household_necessity_share")
        out = {}
        for layer in sorted(households):
            spend = ctx.formula("consumption")(island, layer, config, pi)
            planned = spend - retail_keep(island, ctx, layer, spend, tax)
            income = needs.real_income(island, config, planned, households[layer]["persons"])
            out[layer] = round_money(needs.necessity_budget(config, planned, income) * share)
        return out

    @staticmethod
    def _household_steps(
        island: IslandState,
        ctx: StageContext,
        b: _Buyer,
        budget: int,
        band: tuple[int, int],
        power: str,
        keep: int = 0,
    ) -> list[tuple[int, int]]:
        """家計の層の電気の段の注文（量, 指値。高い指値から。LB-47）。

        真ん中はいつもの電気料金（needs.centre_price）、段は household.price_curve の倍率と、前の
        電気料金の値幅 band の中に等しい間隔で置く power.household_band_steps の段（上端の段は
        いつも出す）。段 p で買う量（累積）は「要る量 ×（p ÷ 真ん中）^(−弾力性)」と予算 budget
        （税込み）で払える量の少ないほうで、要る量より多くは買わない。どの値段で約定しても払う額は
        curve_cost を超えないので、その額を1つ取り置く。使えるお金が足りなければどの段も同じ割合で
        減らす（衣料の _household_curve と同じ）。b.curve に予算の縛りのない曲線を残す（UI-89）。
        keep は使えるお金から先に除いて残す額（資本家階級の食べ物の額。LB-50）。
        """
        config = ctx.config
        low, high = band
        steps = max(1, int(config.get("power.household_band_steps")))
        extra = tuple(
            low + (high - low) * k // (steps - 1) if steps > 1 else high for k in range(steps)
        )
        centre = needs.centre_price(island, config, power)
        elasticity = needs.elasticity_of(config, power)
        multiples = config.get("household.price_curve")

        def orders(money: int) -> list[tuple[int, int]]:
            return elastic_orders(
                b.need, b.need, centre, elasticity, multiples, band, money, 0, b.tax, extra
            )

        b.curve = orders(10**18)  # 予算の縛りのない曲線
        out = orders(budget) if budget > 0 else []
        cost = curve_cost(out, 0, b.tax)
        b.wanted = cost
        money = max(0, funds.available(island, b.payer) - keep)
        if cost > money:
            out = [(q * money // cost, lim) for q, lim in out] if cost > 0 else []
            out = [(q, lim) for q, lim in out if q > 0]
            cost = curve_cost(out, 0, b.tax)
        if cost > 0:
            b.reserved = cost
            funds.commit(island, b.payer, cost)
        return out

    @staticmethod
    def _note_homes(
        notice: dict[str, int],
        layer_got: dict[str, int],
        buyers: list[_Buyer],
        owners: list[int],
        orders: list[Order],
        got_of: list[int],
        result: auction.Result,
    ) -> None:
        """送電網の家計に届いた電力を数える（UI-89。計算には使わない）。

        short（電力の不足）は、施設と家計の要る量の合計のうち、売りに出た発電では足りない分。
        不足で料金が上がり、家計が払えずに発電が少しだけ売れ残った網でも、足りない分は不足のまま
        数える（2026-12-28。前は発電が全部売れたかで分けていて、少しでも売れ残ると不足が 0 に
        なり、同じ不足が「払えない」に化けた）。
        unaffordable は、売れ残った発電のうち、お金があれば家計が使えた分: 家計が予算の縛りで買え
        なかった量（値段の曲線がその値段で買う量 − 予算の中で出した注文のうちその値段で約定する量。
        値段が高くて控えた分は入れない）で、売れ残りが上限。
        発電所の操業目標は家計の要る量で決まる（MK-23）ので、売りに出た量は動ける能力から燃料・
        人手の足りない分を除いた量になり、人手が足りずに全部売れた網は電力不足に数える。"""
        ordered = [0] * len(buyers)
        for o, order in zip(owners, orders, strict=True):
            if auction.buy_limit(order, result.high) >= result.price:
                ordered[o] += order.quantity
        unpaid = 0
        for i, b in enumerate(buyers):
            if not b.layer:
                continue
            notice["home"] += b.need
            layer_got[b.layer] = layer_got.get(b.layer, 0) + got_of[i]
            wanted = b.need
            if b.curve is not None:
                wanted = sum(q for q, lim in b.curve if lim >= result.price)
            unpaid += max(0, min(b.need, wanted) - ordered[i])
        notice["short"] += max(0, sum(b.need for b in buyers) - result.supply)
        notice["unaffordable"] += min(unpaid, result.supply - result.volume)

    @staticmethod
    def _home_stats(
        island: IslandState,
        totals: dict[str, int],
        notice: dict[str, int],
        layer_needs: dict[str, int],
        layer_got: dict[str, int],
    ) -> None:
        """家計が電気を使えたかの統計（UI-89）: power.household_unaffordable（家計の要る量のうち、
        発電が売れ残っているのに電気料金を払えずに使えなかった割合）、power.short_supply（要る量の
        うち、売りに出た発電では足りない割合。本当の電力不足）、power.household.<層>（層に届いた
        割合）。power.shortage（records）は意味を変えない。"""
        stats = island.stats
        if totals["demand"]:
            stats["power.short_supply"] = notice["short"] / totals["demand"]
        if notice["home"]:
            stats["power.household_unaffordable"] = notice["unaffordable"] / notice["home"]
        for layer, need in sorted(layer_needs.items()):
            if need > 0:
                stats[f"power.household.{layer}"] = min(1.0, layer_got.get(layer, 0) / need)

    @staticmethod
    def _power_limit(
        island: IslandState, ctx: StageContext, b: _Buyer, reference: int, power: str
    ) -> int:
        """電力の買い注文の指値（税抜き）。

        施設は、ほかの値段のままで変動費の利益が0になる電気料金まで（国庫直轄はいつも今の電気料金
        までは買う）。家計の層は、使う額（式 consumption）の power.household_share までで
        買える値段。
        品切れが続いても、払えない値段まで電気料金が上がり続けないようにする。
        """
        config = ctx.config
        if b.run is not None:
            f = b.run.f
            rate = freight.facility_rates(island, ctx.defs, config).get(f.id, 0)
            wage = f.economy.get("wage", island.economy.average_wage)
            prices = ship_orders.prices_for(ctx.defs, config, f, island.economy.prices)  # FX-117
            band = config.get("market.band")
            subsidy = production_subsidy_rate(island, ctx.defs, config, f, ctx.turn)
            limit = input_limit(
                ctx.defs, config, f, power, prices, wage, rate, band, subsidy=subsidy
            )
            return limit if is_self_supporting(f) else max(limit, reference)
        assert b.layer is not None
        budget = ctx.formula("consumption")(island, b.layer, config, inflation(island.economy))
        share = round_money(budget * config.get("power.household_share"))
        return share * QUANTITY_SCALE // max(1, b.need) * BASIS // (BASIS + b.tax)

    def _settle(
        self,
        island: IslandState,
        ctx: StageContext,
        result: auction.Result,
        buyers: list[_Buyer],
        owners: list[int],
        sellers: list[tuple[_Run, int]],
        power: str,
    ) -> None:
        """電気代を払う（買い手 → 発電所。家計は消費税も）。owners は注文ごとの買い手の番号。"""
        config = ctx.config
        paid_by_layer = island.scratch.setdefault("household_power", {})
        bought = island.scratch.setdefault("household_bought", {})
        for b_index, s_index, qty in auction.match(result.bought, result.sold):
            buyer = buyers[owners[b_index]]
            plant = sellers[s_index][0].f
            amount = money_of(result.price, qty)
            tax = part(amount, buyer.tax)
            levy, short = planning.split_gap(tax)  # 取引税か価格の補助（PL-60）
            seller = entity_of(config, plant)
            funds.pay(island, buyer.payer, seller, amount - short, "electricity", committed=True)
            funds.pay(island, buyer.payer, ledger.GOV, levy, "tax_consumption", committed=True)
            if buyer.layer is not None:
                planning.note_gap(island, levy, short, seller, plant.id)
            buyer.reserved -= amount + tax
            books.add(island, plant.id, books.SALES, amount)
            if buyer.run is not None:
                books.add(island, buyer.run.f.id, books.ELECTRICITY, amount)
            else:
                assert buyer.layer is not None
                paid_by_layer[buyer.layer] = paid_by_layer.get(buyer.layer, 0) + amount + tax
                bought[power] = bought.get(power, 0) + qty
                books.add_sector(island, books.HOUSEHOLDS, "electricity", amount)
                books.add_sector(island, books.HOUSEHOLDS, "tax", tax)
            island.trades.append(TradeRecord(power, buyer.name, f"fac:{plant.id}", qty, amount))
        for buyer in buyers:
            funds.release(island, buyer.payer, buyer.reserved)
            buyer.reserved = 0

    @staticmethod
    def _update_asks(
        island: IslandState,
        ctx: StageContext,
        sellers: list[tuple[_Run, int]],
        result: auction.Result,
        power: str,
    ) -> None:
        """発電所の希望価格を見直す（売りに出した量と売れた量で）。"""
        update = ctx.formula("price_update")
        shortage = result.unfilled_demand / result.demand if result.demand else 0.0
        for (run, out), sold in zip(sellers, result.sold, strict=True):
            offered = fac.scale(out, run.rate)
            run.f.economy.setdefault("sales", {})[power] = [offered, sold, 0]
            asks = run.f.economy.setdefault("ask", {})
            ask = asks.get(power, result.price)
            asks[power] = max(
                result.low, min(result.high, update(ask, offered, sold, shortage, ctx))
            )

    def _unplugged(self, island: IslandState, ctx: StageContext, power: str) -> set[int]:
        """電力を使う施設のうち、発電所（止まっているものも数える）のない送電網にある施設の番号。

        状態を「電力不足」ではなく「送電網につながっていない」にして、送電線を引けば動くと分かるように
        する。
        """
        return unplugged_users(island, ctx.defs, power)

    @staticmethod
    def _grids(island: IslandState, defs: Defs) -> dict[tuple[int, int], int]:
        """送電網: 施設や住宅のマスと、電力を通す送電網のマスの、上下左右につながったまとまり。
        陸でないマスの施設（浅瀬の埋め立ての現場。W-293）は送電網を中継しない（ネオンの見直し
        #9629。工事中だけ入り江の対岸とつながり、済むと切れていた。平地になってから線を引く）。"""
        nodes = {
            (f.x, f.y)
            for f in island.facilities
            if fac.on_map(f) and fac.is_land(defs, island.tile(f.x, f.y).terrain)
        }
        nodes |= {(t.x, t.y) for t in island.tiles if t.infra and infra.carries_power(defs, t)}
        grid_of = {}
        for i, group in enumerate(components(island, nodes)):
            for pos in group:
                grid_of[pos] = i
        return grid_of

    # --- 状態とログ ------------------------------------------------------------

    @staticmethod
    def _update_status(
        island: IslandState,
        f: Facility,
        rate: int,
        cause: str,
        products: list[str] | None = None,
        power: str = "",
        defs: Defs | None = None,
    ) -> None:
        """稼働率と理由を書き、止まったとき・動き出したときにログを出す。

        電力でない原料が高くて止まったときは、作る物 products の売り値と原料の両方を書く
        （facility_stopped_unprofitable。売り値が安いのか原料が高いのかを決めつけない。2026-11-14）。
        国の施設が高くて買えない物は、学校と大学では教材、病院では薬の元（PO-76）と書く。

        止まっている間に理由が変わったとき（災害から売れ行きへ、など）も、止まっている間に1度
        だけその理由を知らせる（知らせた理由は ext["stop_causes"]。動き出したら消す）。
        """
        before_rate, before_status = f.operating_rate, f.status
        f.operating_rate = rate
        f.status = cause if rate < fac.FULL else stops.NONE
        where = fac.where(f)  # 町の中の店は町のマス（負の座標で知らせない）
        stopped = rate == 0 and (before_rate > 0 or before_status == stops.STARTING)
        if stopped:
            f.ext["stop_causes"] = []
        told = f.ext.get("stop_causes")
        if rate == 0 and (stopped or (cause != before_status and cause not in (told or []))):
            kind, _, good = cause.partition(":")
            args = {**where, "good": good} if good else where
            key = f"facility_stopped_{kind}"
            if kind == "input_price" and good and good != power and products:
                key, args = "facility_stopped_unprofitable", {**args, "goods": products}
            if kind == stops.PUBLIC_PRICE and defs and defs.facilities[f.kind].get("health"):
                key = "facility_stopped_medicine_price"
            island.log.append(LogEntry(key, args))
            f.ext["stop_causes"] = [*(told or []), cause]
        elif rate > 0 and before_rate == 0:
            f.ext.pop("stop_causes", None)
            started = before_status == stops.STARTING
            kind = "facility_started" if started else "facility_restarted"
            island.log.append(LogEntry(kind, where))

    @staticmethod
    def _spread_pollution(island: IslandState, ctx: StageContext) -> None:
        """汚染: 施設のマスで一番濃く、radius マス先に向かって薄くなる。"""
        totals: dict[tuple[int, int], int] = {}
        hidden: dict[tuple[int, int], dict[str, float]] = {}
        for f in island.facilities:
            pollution = ctx.defs.facilities[f.kind].get("pollution")
            if not pollution or not f.built or f.operating_rate <= 0 or not fac.on_map(f):
                continue
            # 建て増した施設は規模の分だけ多く汚す（段6 A3）
            amount = fac.scale(fac.scaled(f, to_milli(pollution["amount"])), f.operating_rate)
            radius = pollution["radius"]
            for pos in within(island, (f.x, f.y), radius):
                share = amount * (radius + 1 - distance(pos, (f.x, f.y))) // (radius + 1)
                totals[pos] = totals.get(pos, 0) + share
                if f.ext.get("hidden"):
                    hidden.setdefault(pos, {})[str(f.id)] = from_milli(share)
        for tile in island.tiles:
            left = nature.decay_fallout(tile, ctx.config)  # 核の汚染が年月をかけて薄れる（MI-46）
            tile.pollution = round(from_milli(totals.get((tile.x, tile.y), 0) + left))
            sources = hidden.get((tile.x, tile.y))
            if sources:
                tile.ext["hidden_pollution"] = sources
            else:
                tile.ext.pop("hidden_pollution", None)


# --- 命令 -------------------------------------------------------------------------


def check_change_recipe(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    """作り方の変更（フェーズ3-2）は国営の施設だけ。民営は 12 ターンごとに自分で見直す。"""
    f = island.facility_at(payload["x"], payload["y"])
    if f is None or defs.facilities[f.kind].get("buildable") is False:
        raise OrderFailed("reason_no_facility")
    if f.owner != OWNER_STATE:
        raise OrderFailed("reason_not_state_owned", facility=f.kind)
    recipe = payload["recipe"]
    if recipe not in defs.facilities[f.kind]["recipes"]:
        raise OrderFailed("reason_unknown_recipe", facility=f.kind)
    if recipe == f.ext.get(fac.RECIPE_NEXT, f.recipe):
        raise OrderFailed("reason_recipe_unchanged", facility=f.kind)
    problem = fac.switch_problem(defs, island, f, recipe)
    if problem is not None:
        raise OrderFailed(problem[0], **problem[1])


def change_recipe(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """このターンの市場の段で作り方を替える（その市場で新しい原料を買い、前の作り方の物を売る）。
    次のターンは稼働率が半分。"""
    f = island.facility_at(payload["x"], payload["y"])
    assert f is not None
    if payload["recipe"] == f.recipe:  # 替える前に取り消した
        f.ext.pop(fac.RECIPE_NEXT, None)
    else:
        f.ext[fac.RECIPE_NEXT] = payload["recipe"]


def check_pause_facility(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    """国営の施設の休止と再開（FM-102）。再開（resume）は、休止にした施設ならいつでも出せる。"""
    f = island.facility_at(payload["x"], payload["y"])
    if f is None:
        raise OrderFailed("reason_no_facility")
    if f.owner != OWNER_STATE:
        raise OrderFailed("reason_not_state_owned", facility=f.kind)
    if payload.get("resume"):
        if not fac.is_paused(f):
            raise OrderFailed("reason_not_paused", facility=f.kind)
        return
    fdef = defs.facilities[f.kind]
    if fdef.get("category") not in PAUSABLE or fdef.get("buildable") is False or is_on_sale(f):
        raise OrderFailed("reason_not_pausable", facility=f.kind)
    if fac.is_paused(f):
        raise OrderFailed("reason_already_paused", facility=f.kind)
    if not f.built:
        raise OrderFailed("reason_under_construction", facility=f.kind)
    if ship_orders.backlog(f) > 0:
        raise OrderFailed("reason_pause_ship_orders", facility=f.kind)


def pause_facility(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """施設を休止にする・再開する。このターンの雇用の段から効く。"""
    f = island.facility_at(payload["x"], payload["y"])
    assert f is not None
    if payload.get("resume"):
        f.ext.pop(fac.PAUSED, None)
        fund_resume(island, ctx.defs, ctx.config, f, Payer(ledger.GOV, STATE_FACILITIES))
    else:
        f.ext[fac.PAUSED] = {"turn": ctx.turn, "crew": fac.pause_share(ctx.config)}


def register(registry: Registry) -> None:
    registry.add_stage(Production())
    registry.add_order(
        OrderHandler("change_recipe", execute=change_recipe, check=check_change_recipe)
    )
    registry.add_order(
        OrderHandler("pause_facility", execute=pause_facility, check=check_pause_facility)
    )
    registry.add_formula("output_rate", output_rate)
    registry.add_formula("power_target", power_target)
    registry.add_formula("power_level", power_level)
