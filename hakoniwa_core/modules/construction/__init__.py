"""施設の建設と取り壊し（命令）と、工事の進み（段）。

建設の命令は工事中の施設を置くだけです。資材は市場の段で国の倉庫から先に使い、足りない分を
市場で買います。人手は雇用の段で通勤圏から島の平均賃金で雇います。資材と賃金は国庫が払い
（国の工事）、そろった分だけこの段で工事が進みます。払った額が施設の設備の額になり、
完成すると減価償却が始まります。独立採算の施設には、完成のときに政府が運転資金を出資します。

民営工場の参入（フェーズ2-2、参入と撤退の段）で建つ工事は、施設が自分の預金（出資と建設資金の
融資と、参入のときに先に受け取った設備投資補助）から払います。完成すると、建設資金の返済が据え置きの
後から始まり、設備投資補助をかかった設備の額で計算し直して差を受け取ります。命令で建てた銀行は、完成すると国営銀行として開業し、政府が資本金
（島の預金の banking.entry_capital）を出資します。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra, ledger, monuments, stock, stops
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    CONSTRUCTION,
    SUBSIDIES,
    Payer,
    arrears,
    banks,
    books,
    count_subsidy,
    default_accounting,
    dismissal,
    facility_entity,
    freight,
    funds,
    is_bank,
    is_private_site,
    is_seized,
    is_self_supporting,
    owner_entity,
    recycling,
    retail,
)
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy import public_housing as pub
from hakoniwa_core.economy.prices import plan_own_materials, site_material_cost
from hakoniwa_core.economy.start import fund_facility, init_facility, operating_capital
from hakoniwa_core.modules import infrastructure
from hakoniwa_core.naming import assign_serial
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import (
    ORDER_PENDING,
    OWNER_PRIVATE,
    OWNER_STATE,
    Facility,
    IslandState,
    LogEntry,
)
from hakoniwa_core.trade import closed
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import part, to_basis


def check_build(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    kind = payload["facility"]
    if payload.get("crane"):  # 港の荷役のクレーン（W-310）
        problem = fac.crane_problem(defs, island, payload["x"], payload["y"])
        if problem is not None:
            raise OrderFailed(problem[0], **problem[1])
        return
    if kind in defs.facilities and defs.facilities[kind].get("buildable") is False:
        raise OrderFailed("reason_not_buildable", facility=kind)
    problem = fac.placement_problem(
        defs, island, kind, payload["x"], payload["y"], payload.get("recipe"), expand=True
    )
    if problem is not None:
        raise OrderFailed(problem[0], **problem[1])
    if payload.get("hidden") and "hide" not in defs.facilities.get(kind, {}):
        raise OrderFailed("reason_cannot_hide", facility=kind)
    if payload.get("note") and not monuments.is_monument(defs, kind):
        raise OrderFailed("reason_note_not_monument", facility=kind)
    if monuments.is_monument(defs, kind):
        problem = monuments.problem(defs, island, kind)
        if problem is not None:
            raise OrderFailed(problem[0], **problem[1])
        note = monuments.inscription_note(payload.get("note", ""))
        lines = note.split("\n") if note else []
        if len(lines) > monuments.NOTE_LINES or any(len(x) > monuments.NOTE_CHARS for x in lines):
            raise OrderFailed(
                "reason_monument_note", lines=monuments.NOTE_LINES, chars=monuments.NOTE_CHARS
            )


def build(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    kind, x, y = payload["facility"], payload["x"], payload["y"]
    if payload.get("crane"):  # 港の荷役のクレーン（W-310）
        problem = fac.crane_problem(ctx.defs, island, x, y)
        if problem is not None:
            raise OrderFailed(problem[0], **problem[1])
        name = payload.get("name", "")
        start_expansion(island, ctx, island.facility_at(x, y), name, crane=True)
        return
    target = fac.expansion_target(island, kind, x, y)
    if target is not None:  # 同じ施設の建っているマスには建て増す（段6 A3）
        problem = fac.expansion_problem(ctx.defs, island, target)
        if problem is not None:
            raise OrderFailed(problem[0], **problem[1])
        start_expansion(island, ctx, target, payload.get("name", ""))
        return
    # 町の中の店（回7）は、マスを取らない負の位置に置き、町のマスを ext["site"] に持つ
    shop = ctx.defs.facilities[kind].get("site") == "town"
    at = retail.tileless_position(island) if shop else (x, y)
    if monuments.is_monument(ctx.defs, kind):
        # 条件は命令を受けたときと同じ（しきい値は設定から）。満たさなくなっていたら建てない
        problem = monuments.problem(ctx.defs, island, kind, dict(ctx.config.get("monuments")))
        if problem is not None:
            raise OrderFailed(problem[0], **problem[1])
    f = Facility(
        id=island.next_facility_id(),
        kind=kind,
        x=at[0],
        y=at[1],
        recipe=payload.get("recipe") or fac.default_recipe(ctx.defs, kind) or "default",
        owner=OWNER_STATE,  # 命令で建てるのは国営（民営の工場が自分で建つのはフェーズ2-2から）
        accounting=default_accounting(ctx.defs, island, kind, OWNER_STATE),
        name=payload.get("name", "").strip(),
        economy={"capital": 0},
    )
    # 段階の作り方（機械化・近代化）を選んだ農場は、初めからその段階で建ち、その段階までの工事の
    # 工期と資材を足す（W-257。手作業のまま機械化の作り方で動かさない）
    grade = fac.build_grade(ctx.defs, kind, f.recipe)
    turns = fac.build_spec(ctx.defs, kind, f.recipe)[0]
    if grade:
        f.ext[fac.GRADE] = grade
        f.ext[fac.GRADE_BUILD] = grade
    # 体制（権威主義の公共事業）で工期を変える（フェーズ3-4）
    factor = planning.build_factor(island, ctx.defs)
    if factor != 1.0 or grade:
        f.ext["build_total"] = max(fac.FULL, round(turns * factor * fac.FULL))
    if payload.get("hidden"):  # 地下に造る: 工期が延び、資材が増える。ほかの国には見えない（MI-62）
        hide = ctx.defs.facilities[kind]["hide"]
        f.ext["hidden"] = True
        island.ext.setdefault("hidden_places", []).append({"x": x, "y": y, "from": ctx.turn})
        f.ext["materials_factor"] = hide["materials_factor"]
        f.ext["build_total"] = max(f.ext.get("build_total", 0), round(hide["turns"] * fac.FULL))
    if shop:
        f.ext[fac.SITE] = [x, y]
    if monuments.is_monument(ctx.defs, kind):
        monuments.stamp(ctx.defs, island, f, ctx.turn, payload.get("note", ""))
    assign_serial(island, f)
    if island.has_economy:
        plan_own_materials(island, ctx.defs, ctx.config, f)  # 資材をその場で作るか（W-289）
        f.ext["material_estimate"] = site_material_cost(island, ctx.defs, ctx.config, f)
    island.facilities.append(f)
    island.log.append(LogEntry("construction_started", {"facility": kind, "x": x, "y": y}))


def queued_materials(island: IslandState, defs: Defs, config: GameConfig) -> dict[str, int]:
    """命令の列で待っている国の工事（建設・建て増し・森の伐採・埋め立て・探鉱）が使う資材（財 → 1000
    分の 1 単位）。まだ工事になっていないので、工事中の施設の残り（autoplan._reserved_materials）
    には入っていない。国の倉庫に残す量を見るのに使う（MK-64）。"""
    sites = {
        "clear_forest": config.get("clearing.facility"),
        "reclaim": config.get("reclamation.facility"),
        "explore": config.get("explore.facility"),
    }
    total: dict[str, int] = {}
    for order in island.orders:
        payload = order.payload
        kind = payload.get("facility") if order.kind == "build" else sites.get(order.kind)
        if order.status != ORDER_PENDING or kind not in defs.facilities:
            continue
        fdef = defs.facilities[kind]
        if payload.get("crane"):
            materials = fdef.get("crane", {}).get("materials", {})
        else:
            materials = fac.build_spec(defs, kind, payload.get("recipe"))[1]
        factor = fdef.get("hide", {}).get("materials_factor", 1) if payload.get("hidden") else 1
        for good, qty in materials.items():
            total[good] = total.get(good, 0) + round(qty * factor)
    return total


def start_expansion(
    island: IslandState,
    ctx: StageContext,
    target: Facility,
    name: str = "",
    crane: bool = False,
) -> Facility:
    """施設 target の建て増しの工事を始める（段6 A3）。工事は町の中の店と同じくマスを取らない負の
    位置に置き、働く場所（SITE）を target のマスにする。資材・人手・お金の出どころは新しく建てる
    工事と同じで、済むと target の規模を 1 つ上げる（_merge_expansion）。工事の間も target は
    動く。"""
    at = retail.tileless_position(island)
    f = Facility(
        id=island.next_facility_id(),
        kind=target.kind,
        x=at[0],
        y=at[1],
        recipe=target.recipe,
        owner=target.owner,
        accounting=target.accounting,
        name=name.strip(),
        economy={"capital": 0},
        ext={fac.SITE: [target.x, target.y], fac.EXPANDS: target.id},
    )
    turns = ctx.defs.facilities[target.kind]["construction"]["turns"]
    steps = fac.grade_steps(ctx.defs, target.kind)
    size = fac.size_of(target) + fac.pending_expansions(island, target)
    factor = 1 if crane else fac.expansion_factor(ctx.defs, target.kind, size)
    if crane:  # クレーンの工事は資材・人手・工期がクレーンのもの（W-310）
        f.ext[fac.CRANE] = True
        turns = ctx.defs.facilities[target.kind]["crane"]["turns"]
    if factor != 1:  # 良い場所を使い切った後の建て増しは、資材も人手も多く要る（W-310）
        f.ext["materials_factor"] = factor
        f.ext["labor_factor"] = factor
    if steps:  # 農場は規模でなく段階を上げる工事（W-190）。工期と資材はその段階のもの
        step = steps[fac.grade_of(target)]
        f.ext[fac.GRADE_TO] = step["grade"]
        turns = step["turns"]
    factor = planning.build_factor(island, ctx.defs)
    if factor != 1.0 or steps or crane:
        f.ext["build_total"] = max(fac.FULL, round(turns * factor * fac.FULL))
    if island.has_economy:
        f.ext["material_estimate"] = site_material_cost(island, ctx.defs, ctx.config, f)
    island.facilities.append(f)
    if crane:
        island.log.append(LogEntry("crane_started", {"x": target.x, "y": target.y}))
        return f
    if steps:
        island.log.append(
            LogEntry(
                "grade_started",
                {
                    "facility": target.kind,
                    "x": target.x,
                    "y": target.y,
                    "grade": steps[fac.grade_of(target)]["name"],
                },
            )
        )
        return f
    island.log.append(
        LogEntry(
            "expansion_started",
            {
                "facility": target.kind,
                "x": target.x,
                "y": target.y,
                "size": fac.size_of(target) + 1,
            },
        )
    )
    return f


def check_demolish(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    x, y = payload["x"], payload["y"]
    if not island.in_bounds(x, y):
        raise OrderFailed("reason_out_of_bounds")
    if island.capital == (x, y):
        raise OrderFailed("reason_capital_building")
    f = island.facility_at(x, y)
    if f is None and not infra.has_any(island.tile(x, y)) and not infra.queued_at(island, x, y):
        raise OrderFailed("reason_nothing_to_demolish")
    if f is not None and defs.facilities[f.kind].get("category") == "finance":
        raise OrderFailed("reason_cannot_demolish", facility=f.kind)
    if f is not None and (f.owner == OWNER_PRIVATE or "foreclosed" in f.economy):
        raise OrderFailed("reason_private_demolish", facility=f.kind)


def check_demolish_settings(
    island: IslandState, payload: dict[str, Any], defs: Defs, config: GameConfig
) -> None:
    """取り壊しの確かめ（設定の要る所）: 補償つきの立ち退きが入のとき、補償の要る体制（民主主義）の
    国は、人の住む町を命令 demolish で取り壊せない（命令 evict で補償してから。W-287、PO-74）。"""
    from hakoniwa_core.modules.population import eviction

    eviction.check_demolish(island, payload, defs, config)


def demolish(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """施設を取り壊す。施設がなければ、マスのインフラ（送電網など）と並んでいる工事をすべて外す。

    施設の在庫は国の倉庫に戻し、独立採算の施設の預金は出資の払い戻しとして持ち主に返す。
    """
    x, y = payload["x"], payload["y"]
    f = island.facility_at(x, y)
    if f is None:
        infra.clear(island.tile(x, y))
        infra.unqueue(island, x, y)
        freight.forget(island)
        island.log.append(LogEntry("infrastructure_removed", {"x": x, "y": y}))
        return
    # 町を取り壊すと、その町のマスに入っていた店も一緒になくなる（店は町のマスに属する。残すと、
    # 属する町のない店が送電網や住宅の数え方で落ちる）
    shops = []
    if fac.is_housing(ctx.config, f):
        shops = [s for s in island.facilities if s.ext.get(fac.SITE) == [x, y]]
    for gone in [*shops, f]:
        remove(island, gone, ctx)
    island.log.append(LogEntry("facility_demolished", {"facility": f.kind, "x": x, "y": y}))


def remove(island: IslandState, f: Facility, ctx: StageContext) -> None:
    """施設を島から取り除く（取り壊し・立ち退きと、終わった探鉱隊。MI-68）。働いている人は解雇し、在庫は
    国の倉庫に戻し、独立採算の施設の預金は持ち主に返す。差し押さえ中の施設（町と一緒に取り壊す店）の
    預金は、差し押さえを終えて請求の順に払い、余りだけを元の持ち主に返す。町を取り除くときは、そのマスに
    並んでいる国の住宅の工事も取り下げる。"""
    from hakoniwa_core.modules.failures import close_foreclosure

    # まだ働いている人は全員解雇し、手当を払う（預金の分け方より先。LB-43）
    dismissal.on_removal(island, ctx.defs, ctx.config, f, ctx.turn)
    ship_orders.cancel_all(island, ctx.config, f)  # 造船所の前注文（FX-60）
    sell_leftover_stock(island, f)
    if is_seized(f):
        # 差し押さえ中の店（W-287 の見直し #9627）: 預金（立ち退きの補償・在庫の代金を含む）は、
        # 管財人の運転資金 → 未払い賃金 → 未払いの税 → 貸し手の順に払い、余りだけを元の持ち主へ
        # （差し押さえた施設を取り壊す firms._foreclosures と同じ。担保の物の補償金から先に債権者へ
        # 払う物上代位）。close_accounts は差し押さえの請求を見ず、預金を全部持ち主へ返してしまう
        close_foreclosure(island, f)
    else:
        close_accounts(island, f)
    if fac.is_housing(ctx.config, f) and pub.drop_works(island, (f.x, f.y)):
        # 町を取り除いたマスに並んでいた国の住宅の工事は取り下げる（W-287 の見直し #9627。残すと、
        # 同じターンの住宅の段が更地に町を建て直す）
        island.log.append(LogEntry("housing_works_dropped", {"x": f.x, "y": f.y}))
    stock.move_to_warehouse(f.stock, island.warehouse, ctx.turn, ctx.defs.goods)
    recycling.scrap_facility(island, ctx.defs, ctx.config, f)  # 残った設備の金属（FM-88）
    island.facilities.remove(f)
    # 陸でないマスの施設（浅瀬の埋め立ての現場。W-293）は運賃の道の重みに入るので、同じターンの
    # 後の命令と段のために道と率を捨てる（ネオンの確かめ #9646。陸の施設は重みに入らない）
    if fac.on_map(f) and not fac.is_land(ctx.defs, island.tile(f.x, f.y).terrain):
        freight.forget(island)


def close_accounts(island: IslandState, f: Facility) -> None:
    """独立採算の施設（戦場や暴動で壊れて直している間も）と民営の工事の預金を、未払い賃金 → 未払いの
    税 → 借入の順に払い（返しきれない借入は貸し倒れ。回3 の倒産と撤退の後の分け方）、残りの預金を
    持ち主に返して、出資を消す。
    払いきれなかった未払い賃金は、国営の施設なら政府が引き継ぎ、民営なら消える。外貨が残っていれば、
    売れたときに渡す先（払いきれなかった請求と持ち主）を書き残す（trade/closed.py。FX-116）。"""
    if not island.has_economy or not closed.has_account(f):
        return
    entity = facility_entity(f.id)
    owner = owner_entity(f)
    arrears.settle(island, Payer(entity))
    lost: dict[str, int] = {}  # 貸し手 → 返しきれなかった額
    for loan in sorted(banks.loans_by_borrower(island, entity), key=lambda x: x.id):
        banks.repay(
            island, loan, min(banks.outstanding(island, loan), ledger.money(island, entity))
        )
        short = banks.outstanding(island, loan)
        if short > 0:
            lost[loan.lender] = lost.get(loan.lender, 0) + short
        banks.write_off(island, loan, short)
    banks.drop_settled(island)
    left = arrears.write_off(island, entity)
    left[arrears.LOANS] = lost
    if owner == ledger.GOV:
        for holder, value in sorted(left.pop(arrears.WAGES).items()):
            arrears.add_wages(island, ledger.GOV, holder, value)
    ledger.pay(island, entity, owner, ledger.money(island, entity), "equity_return")
    for name, value in sorted(ledger.holdings(island, owner, ledger.EQUITY).items()):
        if name.endswith(f"/{entity}"):
            ledger.cancel(island, owner, ledger.EQUITY, entity, value, "equity_return")
    closed.leave(island, f, owner, left)


def sell_leftover_stock(island: IslandState, f: Facility) -> None:
    """取り除く独立採算の施設と民営の工事の在庫を、国が市場の値段で引き取る（代金は施設に入り、
    close_accounts で未払い賃金から順に分ける。回3。Codex E25）。在庫は呼ぶ側が国の倉庫に移す。
    国が建てている途中の現場の資材は、国の物なので買わない。壊れて直している施設の在庫は、施設の物。"""
    own = is_self_supporting(f) or is_private_site(f) or bool(f.ext.get("repair"))
    if island.has_economy and own and closed.has_account(f):
        arrears.sell_stock_to_state(island, facility_entity(f.id), f.stock)


# 資材があるのに人手が0のまま、このターン数続いた工事をログで知らせる（その後は進むまで出さない）
NO_WORKERS_TURNS = 2
# 資材が足りずに進まないまま、このターン数続いた工事をログで知らせる（同じく1度だけ）
NO_MATERIALS_TURNS = 2


def _where(f: Facility) -> dict[str, int]:
    """ログに書く施設の場所。町の中の店は町のマス（施設の位置は負で、本当のマスは ext にある）。"""
    x, y = fac.position(f)
    return {"x": x, "y": y}


def _land_works(config: GameConfig) -> tuple[str, str]:
    """済むと地形を変えて消える現場（森の伐採 IN-44・浅瀬の埋め立て IN-45）の施設の種類。"""
    return (config.get("clearing.facility"), config.get("reclamation.facility"))


class Construction(IslandStage):
    """工事中の施設とインフラの公共事業を、手元の資材と雇えた人手の分だけ進める。"""

    name = "construction"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        from hakoniwa_core.modules.labor import pay_crew

        defs = ctx.defs
        for f in sorted(island.facilities, key=lambda f: f.id):
            if f.built:
                continue
            materials = fac.material_ratio(defs, f)
            labor = fac.construction_labor(defs, f)  # 雇いたい人数がそろえば 1 ターンに 1000 進む
            # 土木業者が届けた工事（1 単位は作業員 1 人・ターン分。W-284）を直に雇った人に足す。
            # 代金は、済んで建ち上がる（建て増しは元の施設へ移る）前に出来高で払う
            contracted = f.ext.pop(infrastructure.contracts.SITE_DONE, 0)
            if contracted and island.has_economy:
                infrastructure.contracts.pay_site(island, ctx.config, f)
            self._watch_workers(island, f, stalled=materials > 0 and labor > 0, more=contracted)
            self._watch_materials(island, f, defs, materials)
            rate = min(fac.ratio(f.workers * 1000 + contracted, labor * 1000), materials)
            if rate <= 0:
                # 進まなかったターン数（わけを問わない）。民営の工事は firms.abandon_turns でやめる
                f.ext["stalled_turns"] = f.ext.get("stalled_turns", 0) + 1
                continue
            f.ext.pop("stalled_turns", None)
            total = fac.total_progress(defs, f)
            before = f.progress
            f.progress = min(before + rate, total)
            # 進んだ分だけ資材を使う。引き算で決めるので、工事全体でちょうど定義の量になる
            for good, qty in sorted(fac.materials_of(defs, f).items()):
                stock.take(f.stock, good, qty * f.progress // total - qty * before // total)
            # 伐採と埋め立ての現場は建って動く施設にならない。済んだら段 clearing・reclamation が
            # 平地にして取り除く
            if f.progress >= total and f.kind not in _land_works(ctx.config):
                pay_crew(island, ctx, f)
                self._complete(island, f, ctx)
        infrastructure.progress(island, ctx)

    @staticmethod
    def _watch_workers(island: IslandState, f: Facility, stalled: bool, more: int = 0) -> None:
        """資材があるのに1人も雇えない工事を数え、続いたらログで知らせる。雇用の段で公共事業費が
        足りずに作業員を雇いきれなかった工事（ext["short_wages"]）は、そのわけで知らせる。more は
        土木業者が届けた工事の量（W-284）。"""
        if not stalled or f.workers > 0 or more > 0:
            f.ext.pop("no_workers_turns", None)
            return
        turns = f.ext.get("no_workers_turns", 0) + 1
        f.ext["no_workers_turns"] = turns
        if turns == NO_WORKERS_TURNS:
            args = {"facility": f.kind, **_where(f)}
            why = "wages" if f.ext.get("short_wages") else "workers"
            if why == "wages" and is_private_site(f):  # 足りないのは会社のお金
                why += "_private"
            island.log.append(LogEntry(f"construction_no_{why}", args))

    @staticmethod
    def _watch_materials(island: IslandState, f: Facility, defs: Defs, materials: int) -> None:
        """足りない資材を ext["waiting"] に書き（施設の状態に出す）、資材がなくて進まない工事が
        続いたらログで知らせる。前のターンの市場で、お金が足りずに注文しきれなかった工事
        （ext["short_funds"]）は、そのわけで知らせる。"""
        if materials >= fac.FULL:
            f.ext.pop("waiting", None)
            f.ext.pop("material_price_wait", None)
            f.ext.pop("no_materials_turns", None)
            return
        f.ext["waiting"] = sorted(
            g
            for g, q in fac.step_materials(defs, f).items()
            if q > 0 and stock.total(f.stock, g) < q
        )
        if materials > 0:
            f.ext.pop("no_materials_turns", None)
            return
        turns = f.ext.get("no_materials_turns", 0) + 1
        f.ext["no_materials_turns"] = turns
        if turns == NO_MATERIALS_TURNS:
            args = {"facility": f.kind, **_where(f), "goods": f.ext["waiting"]}
            why = "funds" if f.ext.get("short_funds") else "materials"
            if why == "funds" and is_private_site(f):
                why += "_private"
            island.log.append(LogEntry(f"construction_no_{why}", args))
            if why == "funds" and isinstance(f.ext.get("short_funds"), str):
                island.log.append(LogEntry(f"funds_limit_{f.ext['short_funds']}", {}))

    @staticmethod
    def _complete(island: IslandState, f: Facility, ctx: StageContext) -> None:
        if fac.expansion_of(f) is not None and not f.ext.get("repair"):
            _merge_expansion(island, f, ctx)
            return
        f.built = True
        f.workers = 0
        f.status = stops.STARTING
        hookup = f.ext.pop(fac.HOOKUP, None)
        if hookup:
            # 民営の工場が工事に含めて引いた引き込みの送電線（FM-84）。引いた後の維持は公共事業が
            # 受け持つ
            line = infra.power_kind(ctx.defs)
            for x, y in hookup.get("tiles", ()):
                if island.in_bounds(x, y):
                    infra.set_level(island.tile(x, y), line, infra.FULL)
            infrastructure.forget_upkeep(island)
        for key in (
            "waiting",
            "short_funds",
            "short_wages",
            "build_total",
            "materials_factor",
            "labor_factor",
            fac.SITE_WORK,
            fac.OWN_MATERIALS,
            fac.GRADE_BUILD,
            "site_short",  # 民営の工事の買い負けと指値（W-292。market の SITE_SHORT・SITE_BIDS）
            "site_bids",
        ):
            f.ext.pop(key, None)
        for key in ("no_materials_turns", "no_workers_turns", "stalled_turns"):
            f.ext.pop(key, None)
        if f.ext.pop("repair", False):
            # 暴動で壊れた施設を直し終えた（フェーズ3-4）。在庫と帳簿と設備の額はそのまま動き出す
            island.log.append(LogEntry("facility_repaired", {"facility": f.kind, **_where(f)}))
            return
        stock.move_to_warehouse(f.stock, island.warehouse, ctx.turn, ctx.defs.goods)
        f.ext[fac.FINISHED] = ctx.turn  # 民営の作り方の見直しが、売り出した後の値段を待つ（回6）
        island.log.append(LogEntry("construction_done", {"facility": f.kind, **_where(f)}))
        if not island.has_economy:
            return
        freight.forget(island)  # 取引の相手が変わるので、運賃の率を計算し直す
        capital = f.economy.get("capital", 0)
        init_facility(
            island,
            ctx.defs,
            ctx.config,
            f,
            dict(island.economy.prices),
            island.economy.average_wage,
        )
        f.economy["capital"] = capital
        if is_bank(ctx.config, f):
            _open_state_bank(island, ctx, f)
        elif f.ext.pop("private_entry", False):
            _start_private(island, ctx, f)
        elif is_self_supporting(f):
            fund_facility(island, ctx.defs, ctx.config, f, Payer(ledger.GOV, CONSTRUCTION))


def rescale_target(defs: Defs, config: GameConfig, f: Facility, size: int) -> None:
    """建て増しで規模が size になった施設 f の操業目標を割り直す（段6 A3）。

    操業目標は全力に対する割合なので、規模が増えた分だけ割り直す（作る量を一度に跳ねさせず、
    売れ行きを見ながら上げる。W-186 回3）。割り直すのは、市場の段の終わりに売れ行きで目標を
    上げ直す施設（電気のほかの物を作る施設）だけ。物を作らない施設（学校・大学・警察・軍の施設）は
    上げ直す道がないので割り直さず、建て増した分の人を予算の許す分だけすぐ雇う。発電所は毎ターン
    電気の需要から目標を決め直す（power_target）ので割り直さない。"""
    power = config.get("power.good")
    outputs = fac.recipe_of(defs, f)["outputs"]
    if "target" in f.economy and any(g != power for g in outputs):
        f.economy["target"] = f.economy["target"] * (size - 1) // size


def rescale_part(defs: Defs, config: GameConfig, f: Facility, before: int, after: int) -> None:
    """小さく建てた施設 f（FM-85）が大きさ before から after（全力の 1 つ分に対する 1000 分の 1）に
    なったときの操業目標の割り直し（rescale_target と同じ施設だけ、before / after 倍）。"""
    power = config.get("power.good")
    outputs = fac.recipe_of(defs, f)["outputs"]
    if "target" in f.economy and any(g != power for g in outputs) and after > 0:
        f.economy["target"] = f.economy["target"] * before // after


def _merge_expansion(island: IslandState, site: Facility, ctx: StageContext) -> None:
    """建て増しの工事が済んだ（段6 A3）: 建て増す施設の規模を 1 つ上げ、工事にかかった設備の額と
    新品の設備を足し、工事の残りの資材を国の倉庫に移して、工事を取り除く。建て増す施設がもうない
    （取り壊された・閉じた）ときは、空いたマスに新しい施設として建てる（マスがふさがっていれば資材を
    倉庫に戻して取り除く）。民営の工事は、預金と融資と出資を建て増す施設へ移す。"""
    defs = ctx.defs
    old = fac.expansion_of(site)
    target = island.facility(old or -1)
    x, y = fac.position(site)
    if target is None or not (target.built or target.ext.get("repair")):
        # 段階やクレーンの工事は新しい施設にならない。資材を倉庫に戻してやめる
        if fac.GRADE_TO in site.ext or site.ext.get(fac.CRANE):
            _drop_expansion(island, site, ctx)
            return
        site.ext.pop(fac.EXPANDS, None)
        site.ext.pop(fac.SITE, None)
        site.ext.pop(fac.PART_FROM, None)  # 新しい施設の資材は、その大きさの分（FM-85）
        if island.facility_at(x, y) is None:
            site.x, site.y = x, y
            for other in island.facilities:  # 同じ施設のほかの建て増しは、この新しい施設を建て増す
                if other.ext.get(fac.EXPANDS) == old:
                    other.ext[fac.EXPANDS] = site.id
            assign_serial(island, site)
            Construction._complete(island, site, ctx)
            return
        _drop_expansion(island, site, ctx)
        return
    if site.owner != target.owner or "foreclosed" in target.economy:
        # 工事の間に元の施設の持ち主が替わった（国有化・民営化・差し押さえ）: 建て増しはやめる。
        # 前の持ち主のお金を新しい持ち主の施設へ移さないため
        _drop_expansion(island, site, ctx)
        return
    stock.move_to_warehouse(site.stock, island.warehouse, ctx.turn, defs.goods)
    if site.ext.get(fac.CRANE):  # クレーンは規模を変えず、港に印を付ける（W-310）
        target.ext[fac.CRANE] = True
        island.facilities.remove(site)
        island.log.append(LogEntry("crane_installed", {"x": x, "y": y}))
        if island.has_economy:
            paid = site.economy.get("capital", 0)
            target.economy["capital"] = target.economy.get("capital", 0) + paid
        return
    from hakoniwa_core.economy import equipment

    grade = site.ext.get(fac.GRADE_TO)
    # 段階を上げてから holdings を取ると、新しい資材をすでに新品で持つ扱いになる。
    by_use = grade is not None and fac.PART in site.ext
    remaining = equipment.holdings(defs, target) if by_use else None
    grown = None  # 小さく建てた施設が大きくなった分（FM-85。全力の 1 つ分に対する 1000 分の 1）
    after = fac.FULL
    had = dict(equipment.kit_of(defs, target))  # 工事の前の新品の設備（FM-85・W-208）
    if grade is None and (fac.PART in target.ext or fac.PART in site.ext):
        # 小さく建てた施設（FM-85）: 工事の大きさ（工事の PART。なければ全力の 1 つ分）だけ大きく
        # する。ちょうど全力の何個分かに届けば、ふつうの施設（その規模）になる
        before = fac.size_of(target) * fac.part_of(target)
        grown = fac.part_of(site)
        after = before + grown
        target.ext.pop(fac.SIZE, None)
        target.ext.pop(fac.PART, None)
        if after % fac.FULL:
            target.ext[fac.PART] = after
        elif after > fac.FULL:
            target.ext[fac.SIZE] = after // fac.FULL
        size = fac.size_of(target)
        rescale_part(defs, ctx.config, target, before, after)
    elif grade is None:
        size = fac.size_of(target) + 1
        target.ext[fac.SIZE] = size
        rescale_target(defs, ctx.config, target, size)
    else:  # 農場の段階を上げる工事（W-190）
        size = fac.size_of(target)
        _raise_grade(island, defs, target, int(grade))
    island.facilities.remove(site)
    if grown is not None:
        share = fac.percent(after)
        island.log.append(
            LogEntry("facility_grown", {"facility": target.kind, "x": x, "y": y, "share": share})
        )
    elif grade is None:
        island.log.append(
            LogEntry("facility_expanded", {"facility": target.kind, "x": x, "y": y, "size": size})
        )
    if not island.has_economy:
        return
    if remaining is not None:
        equipment.add_grade_materials(defs, target, remaining, site)
        if fac.grade_by_use(ctx.config):
            target.ext[fac.MACHINES_BY_USE] = True
    elif grown is not None or grade is not None:
        # 足すのは工事の後と前の新品の設備の差（工事の資材と同じ量）。段階の工事でも足す: 林業場の
        # 近代化のように、前の段階と同じ資材（機械・鋼鉄）を足す段階がある（W-208）
        equipment.grow(defs, target, had)
    else:
        equipment.expand(defs, target)
    target.economy["capital"] = target.economy.get("capital", 0) + site.economy.get("capital", 0)
    freight.forget(island)
    if is_private_site(site):
        _move_private(island, site, target)
        target.economy["entered"] = ctx.turn  # 次の参入は売り出した後の値段を待つ
        for loan in banks.loans_by_borrower(island, facility_entity(target.id)):
            if loan.purpose == banks.CONSTRUCTION and loan.repay_from > ctx.turn + 10**8:
                loan.repay_from = ctx.turn + 1 + ctx.config.get("loans.grace_turns")
    elif grade is None and is_self_supporting(target):
        # 足した規模の分の運転資金を出資する（新しく建てたときの fund_facility の規模 1 つ分）
        payer = Payer(ledger.GOV, CONSTRUCTION)
        amount = operating_capital(island, defs, ctx.config, target, payer)
        amount = amount // size if grown is None else amount * grown // after
        if amount > 0:
            entity = facility_entity(target.id)
            funds.pay(island, payer, entity, amount, "capital_injection")
            ledger.create(
                island, owner_entity(target), ledger.EQUITY, entity, amount, "capital_injection"
            )


def _raise_grade(island: IslandState, defs: Defs, target: Facility, grade: int) -> None:
    """農場 target の段階を grade に上げる（W-190）: 作り方をその段階の同じ作物の作り方にする（畑を
    作り替えている途中なら、畑の作り方もみな替える）。新しい機械や用水路の資材は新品の設備になる。
    要らなくなった働き手は、雇用の段が人手を減らして失業の層へ移す。"""
    target.ext[fac.GRADE] = grade
    target.ext.pop(fac.RECIPE_NEXT, None)
    kind = target.kind

    def remap(table: dict[str, int]) -> dict[str, int]:
        out: dict[str, int] = {}
        for name, share in table.items():
            new = fac.regrade(defs, kind, name, grade)
            out[new] = out.get(new, 0) + share
        return out

    fields = target.economy.get(fac.FIELDS)
    if fields is not None:
        target.economy[fac.FIELDS] = remap(fields)
        for row in target.economy.get(fac.SOWN, []):
            row[0] = fac.regrade(defs, kind, row[0], grade)
    target.recipe = fac.regrade(defs, kind, target.recipe, grade)
    step = fac.grade_steps(defs, kind)[grade - 1]
    island.log.append(
        LogEntry(
            "grade_done",
            {"facility": kind, "x": target.x, "y": target.y, "grade": step["name"]},
        )
    )


def _drop_expansion(island: IslandState, site: Facility, ctx: StageContext) -> None:
    """建て増しの工事をやめる: 残りの在庫を売り、口座を閉じ、資材を国の倉庫に戻して取り除く。"""
    x, y = fac.position(site)
    island.log.append(LogEntry("expansion_dropped", {"facility": site.kind, "x": x, "y": y}))
    sell_leftover_stock(island, site)
    close_accounts(island, site)
    stock.move_to_warehouse(site.stock, island.warehouse, ctx.turn, ctx.defs.goods)
    island.facilities.remove(site)


def _move_private(island: IslandState, site: Facility, target: Facility) -> None:
    """民営の建て増しの工事の預金・建設資金の融資・出資を、建て増す施設へ移す（段6 A3）。"""
    source, dest = facility_entity(site.id), facility_entity(target.id)
    for loan in banks.loans_by_borrower(island, source):
        left = banks.outstanding(island, loan)
        item = ledger.loan_item(loan.id)
        ledger.cancel(island, loan.lender, item, source, left, "equity_transfer")
        ledger.create(island, loan.lender, item, dest, left, "equity_transfer")
        loan.borrower = dest
    ledger.pay(island, source, dest, ledger.money(island, source), "equity_transfer")
    owner = owner_entity(site)
    for name, value in sorted(ledger.holdings(island, owner, ledger.EQUITY).items()):
        if name.endswith(f"/{source}"):
            ledger.cancel(island, owner, ledger.EQUITY, source, value, "equity_transfer")
            ledger.create(
                island, owner_entity(target), ledger.EQUITY, dest, value, "equity_transfer"
            )


def _start_private(island: IslandState, ctx: StageContext, f: Facility) -> None:
    """民営工場の完成: 建設資金の元金を据え置きの後から返し始める。

    設備投資補助は参入のときに見込みの額を先に払ってある（firms の pay_capital_subsidy）。完成の
    ときに、かかった設備の額で計算し直した額との差を払う（多く払っていても返させない）。
    """
    entity = facility_entity(f.id)
    f.economy["entered"] = ctx.turn
    for loan in banks.loans_by_borrower(island, entity):
        if loan.purpose == banks.CONSTRUCTION:
            loan.repay_from = ctx.turn + 1 + ctx.config.get("loans.grace_turns")
    rate = f.ext.pop("subsidy_rate", 0)
    paid = f.ext.pop("subsidy_paid", 0)
    payer = Payer(ledger.GOV, SUBSIDIES)
    due = part(f.economy.get("capital", 0), rate) - paid
    amount = min(due, funds.available(island, payer))
    # 完成のときに払えなかった差と、予算の上限で止まったか（UI-115。払う前に見る）
    capped = 0 < due and amount < due and funds.limit_of(island, payer) == funds.BUDGET_LIMIT
    if amount > 0:
        funds.pay(island, payer, entity, amount, "subsidy")
        books.add(island, f.id, books.SUBSIDY, amount)
    count_subsidy(island, due, amount, capped)


def _open_state_bank(island: IslandState, ctx: StageContext, f: Facility) -> None:
    """命令で建てた銀行の完成: 国営銀行として開業し、政府が資本金を出資する。"""
    from hakoniwa_core.economy.start import invest
    from hakoniwa_core.modules.firms import open_bank

    f.owner = OWNER_STATE
    open_bank(island, ctx, (f.x, f.y), OWNER_STATE)
    total = sum(banks.deposits_of(island, b) for b in banks.bank_list(island))
    want = part(total, to_basis(ctx.config.get("banking.entry_capital")))
    amount = min(want, funds.available(island, Payer(ledger.GOV)))
    invest(island, ledger.GOV, ledger.bank_entity(f.id), amount)
    island.log.append(LogEntry("bank_opened_state", {"x": f.x, "y": f.y, "capital": amount}))


def register(registry: Registry) -> None:
    registry.add_order(OrderHandler("build", execute=build, check=check_build))
    registry.add_order(
        OrderHandler(
            "demolish",
            execute=demolish,
            check=check_demolish,
            check_settings=check_demolish_settings,
        )
    )
    registry.add_stage(Construction())
