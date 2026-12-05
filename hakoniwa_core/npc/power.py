"""NPC ユーザーの電気と燃料の見通しの係（2026-12-05、会議「NPC ユーザーの国の動きを土台から
設計する」）。

標準の計画は、電気を「自分の島で作れる燃料だけ」で考え、足りなくなってから発電所を 1 つ足す（一歩先
しか見ない）。8 か月かかる水力や、外から買う燃料の手当ては間に合わず、石炭のない島は燃料が
尽きると戻らなかった（Steam の 40 年の通しで、石炭なし・川 1 つの島 1 は 30 年目から不足 22% →
40 年目 46%）。

現実の電力の計画（日本の電源開発の計画・各国の電力の長期見通し）は、毎年、数年先の需要を見込み、
自前の水と石炭で足りるか、足りなければ燃料をどこから・どう買うか（長い契約）、地下を探すかを、
原価と外貨で比べて決め、着工は数年かけて順に進める。ここはそれを 1 年に 1 回の見通しと毎月の実行で
行う:

- 年の方針の月（暦の 1 月）に、今の電気の要る量（全部の施設が全力で動いたときと、住民の分。工事中の
  施設も含む）と、去年までの伸びから HORIZON_YEARS 年先の要る量を見込む。伸びは過去の年の伸びの
  中央値で、0 を下回れば 0（見込みを当てに来る数字合わせはしない。覚えに年ごとの量を残す）。
- 発電の力（工事中を含む）を、燃料の出どころで分けて数える: 水力は場所の水で、火力は燃料が
  ①島の中で作れる分 ②結んだ契約で届く分 ③入っている貿易圏の市場に売りが出ている分（商社が輸入
  する）の順に当てて、当たらない火力は数えない（燃料の当てのない火力は止まる）。
- 見込みに標準の計画と同じ余裕（autoplan.POWER_MARGIN）を掛けた量に届かなければ、足す発電所を
  決める。候補は、水の出る場所のある水力・島の石炭（か島で作る石油燃料）の火力・圏の市場で買える
  燃料の火力で、HORIZON_YEARS 年で建てる費用を割った分と動かす原価（今の島の値段と賃金）の和の
  安い順に選ぶ。
- 圏の市場で買う燃料に頼る火力があれば、その燃料を長い契約で押さえる入札（open_tender）を出す。
  期間は見通しの年数、上限の値段は今の燃料の値段。払いは自分の通貨なので外貨は要らない。札が入らず流れたら、市場の輸入のまま
  にして、次の年にまた出す。
- 燃料を外に頼るか、足りない分を埋めきれないとき、島が石炭を持たず探せるなら、石炭を探鉱する
  （explore。見つかれば標準の計画と同じく島の石炭の火力と鉱山が建てられる）。
- 毎月: 計画の着工を 1 つずつ（工事中の発電所が autoplan.MAX_SITES 未満で、資材の当てがあるとき）。
  割り込み: 今建っている発電の力が今の要る量に届かず、工事中の発電所も計画も無ければ、年を待たずに
  見通しを立て直す（停電）。

見る物は島の施設・地形・倉庫・自国の値段と、入っている圏の前のターンの様子（遊ぶ人の画面と同じ）と、
自分の結んだ契約と出した入札だけ。世界の状態は書き換えない。命令ごとに理由を 1 行付ける。

覚え（island.ext["npc"]["power"]）:
- demand: {年: その年の 1 月の要る量（1000 分の 1 単位）}。直近 HISTORY_YEARS 年。
- plan: {"year": 立てた年, "turn": 立てたターン, "target": 見込み×余裕, "have": 数えた発電の力,
  "builds": [[施設, 作り方], ...]（まだ着工していない分）}
- tenders: {燃料: {"turn": 出したターン, "qty": 1 ターンの量}}（燃料ごとに、同じ年に出し直さない。
  燃料が届かずに毎月見直す間も、石炭と石油燃料を交互に毎月出さないように燃料ごとに覚える）
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from hakoniwa_core import exploration, nature
from hakoniwa_core import facilities as fac
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.kinds import is_variant
from hakoniwa_core.economy.prices import unit_cost
from hakoniwa_core.i18n import gettext
from hakoniwa_core.npc.mind import Context, Proposal
from hakoniwa_core.state import ORDER_PENDING, IslandState, WorldState
from hakoniwa_core.trade import contracts as trade_contracts
from hakoniwa_core.trade import tenders as trade_tenders
from hakoniwa_core.trade import traders as trade_traders
from hakoniwa_core.units import QUANTITY_SCALE

NAME = "power"  # 係の名前（Proposal.ministry と覚えの鍵）
HORIZON_YEARS = 5  # 見通しの年数（頼みの文「5 年先」。燃料の長い契約の期間もこれ）
HISTORY_YEARS = 4  # 伸びを見る年数（3 年分の伸び）
MIN_RATES = 2  # 伸びで見込むのに要る年の伸びの数
COAL = "coal"


@dataclass(frozen=True)
class Plant:
    """発電所 1 つ（工事中を含む）の数え方。"""

    kind: str
    recipe: str
    built: bool
    output: int  # 全力で動いたときの発電（水力は場所の水で。1000 分の 1 単位）
    fuel: str | None  # 燃料の財（水力は None）
    fuel_use: int  # 全力の 1 ターンに使う燃料
    # "water"・"home"（島の中）・"contract"・"market"・"short"（契約か圏の市場に頼るのに、燃料が
    # 届いていない。arriving）・"none"（当てなし）
    source: str


def ministry(ctx: Context) -> dict[int, list[Proposal]]:
    """電気と燃料の見通しの係（Ministry）。島ごとに命令の候補を返し、覚えを ctx.memory に書く。"""
    out: dict[int, list[Proposal]] = {}
    for i in sorted(ctx.npc):
        island = ctx.world.islands[i]
        memory = ctx.memory[i].setdefault(NAME, {})
        proposals = _plan_island(ctx, island, memory)
        if proposals:
            out[i] = proposals
    return out


def building_power(memory: dict[str, Any], turn: int) -> bool:
    """ターン turn に係が発電所の着工を出したか（標準の計画の係が同じ月に発電所を重ねて建てない
    ように）。"""
    return memory.get(NAME, {}).get("building_turn") == turn


# --- 見通し ---------------------------------------------------------------------------


def demand_now(island: IslandState, defs: Defs, config: GameConfig) -> int:
    """今の電気の要る量: 施設（工事中を含む）が全力で動いたときに使う量と住民の分（標準の計画と
    同じ数え方）。"""
    from hakoniwa_core import autoplan

    _, demand = autoplan._flows(island, defs, config)
    return demand.get(config.get("power.good"), 0)


def forecast(history: dict[str, int], year: int, now: int, years: int = HORIZON_YEARS) -> int:
    """years 年先の要る量の見込み: 過去の年の伸び（前の年に対する比）の中央値で伸ばす。0 を
    下回れば 0。    伸びが MIN_RATES 年分そろうまでは、今の量（工事中の施設の分を含む）のまま。"""
    points = sorted((int(y), v) for y, v in history.items() if int(y) < year and v > 0)
    points.append((year, now))
    rates = [
        (b / a) ** (1 / (yb - ya)) - 1
        for (ya, a), (yb, b) in zip(points, points[1:], strict=False)
        if a > 0 and yb > ya
    ]
    # 伸びは 2 年分以上の記録がそろってから（建国の 1 年目は施設が一度に建つので、1 年の伸びだけで
    # 5 年を伸ばすと何倍にもなる）
    growth = max(0.0, statistics.median(rates)) if len(rates) >= MIN_RATES else 0.0
    return round(now * (1 + growth) ** years)


def plants(world: WorldState, island: IslandState, defs: Defs, config: GameConfig) -> list[Plant]:
    """島の発電所（工事中を含む）を、燃料の当てのつけ方で数える（モジュールの説明の ①〜③ の順）。"""
    power = config.get("power.good")
    rows: list[tuple[Any, dict, int]] = []
    for f in island.facilities:
        if fac.is_housing(config, f):
            continue
        recipe = fac.recipe_of(defs, f)
        if power not in recipe["outputs"]:
            continue
        rows.append((f, recipe, recipe["outputs"][power]))
    fuel_left = {
        g: home_fuel(island, defs, config, g) + contracted(world, island, g)
        for g in fuels(defs, config)
    }
    home = {g: home_fuel(island, defs, config, g) for g in fuel_left}
    market = market_goods(island, config)
    out = []
    # 建った発電所から先に燃料を当てる（工事中は、建ったときに当てがあるかで数える）
    for f, recipe, output in sorted(rows, key=lambda r: (not r[0].built, r[0].x, r[0].y)):
        water = nature.water_spec(recipe)
        if water is not None:
            share = (
                nature.water_factor(island, defs, water, f.x, f.y, weather=False)
                if f.x >= 0
                else 1.0
            )
            out.append(Plant(f.kind, f.recipe, f.built, round(output * share), None, 0, "water"))
            continue
        fuel, use = _fuel_of(recipe, power)
        if fuel is None:
            out.append(Plant(f.kind, f.recipe, f.built, output, None, 0, "home"))
            continue
        if fuel_left.get(fuel, 0) >= use:
            source = "home" if home.get(fuel, 0) >= use else "contract"
            home[fuel] = home.get(fuel, 0) - use
            fuel_left[fuel] -= use
        elif _home_feasible(island, defs, f.kind, f.recipe):
            # 燃料を島の中で作れる（鉱山・製油所がまだ足りなければ、標準の計画が足りない投入財として
            # 建てる）
            source = "home"
        elif fuel in market:
            source = "market"
        else:
            source = "none"
        if source in ("contract", "market") and arriving(defs, config, f, fuel) is False:
            source = "short"
        counts = source not in ("none", "short")
        out.append(Plant(f.kind, f.recipe, f.built, output if counts else 0, fuel, use, source))
    return out


def arriving(defs: Defs, config: GameConfig, f: Any, fuel: str) -> bool | None:
    """建った火力 f に燃料 fuel が届いているか。届いていない（False）のは、遊ぶ人の施設の画面と同じ
    知らせ「燃料の残りが少ない」（UI-87: その月に使った分より仕入れが少なく、構内の備えが
    power.fuel_notice_turns か月分を切った）が出ているときと、燃料が無くて止まっているとき。
    構内の備えは power.fuel_stock_turns か月分を目標に買い足すので、前の月の売りや契約を当てにしても
    実際には届いていないとき（複数の島が同じ石炭を取り合ったとき・契約の相手が出せないとき）に
    こうなる。工事中は None。"""
    from hakoniwa_core import stops
    from hakoniwa_core.economy import power_fuel_notice

    if not f.built:
        return None
    active = f.economy.get(power_fuel_notice.NOTICES, {}).get("active", [])
    if any(
        e.get("kind") == power_fuel_notice.LOW and e.get("args", {}).get("good") == fuel
        for e in active
    ):
        return False
    if stops.short_of_inputs(config, f.status) and stops.short_good(f.status) == fuel:
        return False
    return True


def fuels(defs: Defs, config: GameConfig) -> list[str]:
    """発電所の燃料になる財（定義の火力の作り方の投入財）。"""
    power = config.get("power.good")
    found = set()
    for fdef in defs.facilities.values():
        for recipe in fdef["recipes"].values():
            if power in recipe["outputs"]:
                found.update(recipe["inputs"])
    return sorted(found)


def home_fuel(island: IslandState, defs: Defs, config: GameConfig, good: str) -> int:
    """島の中で発電に回せる燃料の量（1 ターン）: 施設（工事中を含む）が全力で作る量から、発電所の
    ほかの施設が使う量を引いた残り（標準の計画の作る量と使う量の流れで）。"""
    from hakoniwa_core import autoplan

    supply, demand = autoplan._flows(island, defs, config)
    power = config.get("power.good")
    for f in island.facilities:
        recipe = fac.recipe_of(defs, f)
        if power in recipe["outputs"]:
            demand[good] = demand.get(good, 0) - recipe["inputs"].get(good, 0)
    return max(0, supply.get(good, 0) - demand.get(good, 0))


def contracted(world: WorldState, island: IslandState, good: str) -> int:
    """結んだ契約（入札で落とした分を含む）で毎ターン届く good の量。"""
    return sum(
        c["qty"]
        for c in trade_contracts.of_island(world, island.id)
        if c["buyer"] == island.id
        and c["good"] == good
        and c.get("state") == trade_contracts.ACTIVE
    )


def market_goods(island: IslandState, config: GameConfig) -> frozenset[str]:
    """入っている貿易圏（加盟国が 2 つ以上）の前のターンの市場に売りが出ていた財と、商社が輸入して
    いる財（遊ぶ人の貿易の画面に見える物）。"""
    goods: set[str] = set(trade_traders.imported(island, config))
    for view in trade_traders.views(island).values():
        if view.get("members", 0) >= 2:
            goods.update(view.get("supply", ()))
    return frozenset(goods)


def _fuel_of(recipe: Any, power: str) -> tuple[str | None, int]:
    inputs = [(g, q) for g, q in recipe["inputs"].items() if g != power]
    if not inputs:
        return None, 0
    good, qty = max(inputs, key=lambda gq: gq[1])
    return good, qty


# --- 候補と原価 -----------------------------------------------------------------------


@dataclass(frozen=True)
class Option:
    kind: str
    recipe: str
    output: int
    cost: float  # 電気 1 単位あたり: 建てる費用を見通しの年数で割った分 + 動かす原価
    source: str
    fuel: str | None
    fuel_use: int
    site: tuple[int, int]


def options(
    world: WorldState,
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    taken: Iterable[tuple[int, int]] = (),
) -> list[Option]:
    """今建てられる発電所の候補を、電気 1 単位あたりの原価の安い順に（作り方ごとに 1 つ）。"""
    from hakoniwa_core import autoplan

    power = config.get("power.good")
    prices, wage = autoplan._prices_wage(island, defs, config)
    market = market_goods(island, config)
    # 届いていない燃料（同じ燃料の建った火力が "short"）に頼る火力は、もう建てない
    market -= {p.fuel for p in plants(world, island, defs, config) if p.source == "short"}
    taken = set(taken)
    found: list[Option] = []
    for kind, fdef in sorted(defs.facilities.items()):
        if fdef.get("buildable") is False:
            continue
        for rname, recipe in sorted(fdef["recipes"].items()):
            if is_variant(rname, recipe) or power not in recipe["outputs"]:
                continue
            if not nature.usable(defs, island, recipe):
                continue
            fuel, use = _fuel_of(recipe, power)
            if fuel is None:
                source = "water" if nature.water_spec(recipe) is not None else "home"
            elif autoplan._feasible(defs, island, kind, rname):
                source = "home"  # 島の中で燃料を作れる（鉱山・製油所は標準の計画が後から建てる）
            elif fuel in market:
                source = "market"
            else:
                continue
            site = autoplan._site_for(island, defs, config, kind, rname)
            if site is None or site in taken:
                continue
            output = recipe["outputs"][power]
            water = nature.water_spec(recipe)
            if water is not None:
                output = round(
                    output * nature.water_factor(island, defs, water, *site, weather=False)
                )
            if output <= 0:
                continue
            running = unit_cost(defs, config, kind, recipe, prices, wage)
            build = _build_cost(defs, kind, prices, wage)
            per_unit = build * QUANTITY_SCALE / (output * HORIZON_YEARS * TURNS_PER_YEAR)
            found.append(Option(kind, rname, output, running + per_unit, source, fuel, use, site))
    return sorted(found, key=lambda o: (o.cost, o.kind, o.recipe))


def _build_cost(defs: Defs, kind: str, prices: dict[str, int], wage: float) -> float:
    """建てる費用の見込み: 工事の資材を今の値段で買い、工事の人手に今の賃金を払う額。"""
    spec = defs.facilities[kind]["construction"]
    materials = sum(
        prices.get(g, 0) * q / QUANTITY_SCALE for g, q in spec.get("materials", {}).items()
    )
    return materials + wage * spec.get("labor", 0) * spec.get("turns", 1)


# --- 計画と実行 -----------------------------------------------------------------------


def _plan_island(ctx: Context, island: IslandState, memory: dict[str, Any]) -> list[Proposal]:
    world, defs, config, cal = ctx.world, ctx.defs, ctx.config, ctx.calendar
    if not island.has_economy or island.capital is None:
        return []
    if any(o.status == ORDER_PENDING for o in island.orders):
        return []  # 前の月の命令が行政力を待っている（標準の計画と同じく、片付くまで足さない）
    now = demand_now(island, defs, config)
    counted = plants(world, island, defs, config)
    built_supply = sum(p.output for p in counted if p.built)
    under = [p for p in counted if not p.built]
    plan = memory.get("plan")
    proposals: list[Proposal] = []
    idle = not under and not (plan and plan.get("builds"))
    blackout = built_supply < now and idle
    # 燃料が届かなくなった火力がある: 構内の備え（1.5 か月分を切った）が尽きるのは、どの発電所の
    # 工事（火力 5 か月・水力 8 か月）より早いので、年を待たずに見直す
    runout = idle and any(p.source == "short" for p in counted)
    if cal.year_start or plan is None or blackout or runout:
        history = {str(k): v for k, v in memory.get("demand", {}).items()}
        history[str(cal.year)] = now
        keep = sorted(history, key=int)[-HISTORY_YEARS:]
        memory["demand"] = {y: history[y] for y in keep}
        plan = _make_plan(world, island, defs, config, cal, now, counted, memory)
        memory["plan"] = plan
        if cal.year_start or plan is None:
            why = gettext("年の見通し")
        elif runout:  # 停電していても、わけが燃料なら燃料と書く
            why = gettext("燃料が届かない")
        else:
            why = gettext("停電")
        proposals += _secure_fuel(world, island, defs, config, cal.turn, counted, plan, memory, why)
        proposals += _explore(island, defs, config, counted, plan, why)
    proposals += _start_build(island, defs, config, cal.turn, counted, plan, memory)
    return proposals


def _make_plan(
    world: WorldState,
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    cal: Any,
    now: int,
    counted: list[Plant],
    memory: dict[str, Any],
) -> dict[str, Any]:
    from hakoniwa_core import autoplan

    ahead = forecast(memory.get("demand", {}), cal.year, now)
    target = round(ahead * autoplan.POWER_MARGIN)
    have = sum(p.output for p in counted)
    builds: list[list[str]] = []
    taken: list[tuple[int, int]] = []
    gap = target - have
    # 作り方ごとの候補を安い順に、足りない分が埋まるまで。同じ場所は 2 度使わない。水力は場所ごとに
    # 水が減るので、選ぶたびに候補を出し直す（建てる前なので、仮に選んだ場所を除くだけ）
    while gap > 0 and len(builds) < _most_builds(config):
        found = options(world, island, defs, config, taken)
        if not found:
            break
        best = found[0]
        builds.append([best.kind, best.recipe])
        taken.append(best.site)
        gap -= best.output
    return {
        "year": cal.year,
        "turn": cal.turn,
        "now": now,
        "ahead": ahead,
        "target": target,
        "have": have,
        "builds": builds,
        "short": max(0, gap),
    }


def _most_builds(config: GameConfig) -> int:
    """1 年の計画に並べる発電所の数の上限: 毎月 1 つ着工しても 1 年で並べきれる数。"""
    return TURNS_PER_YEAR


def _start_build(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    turn: int,
    counted: list[Plant],
    plan: dict[str, Any],
    memory: dict[str, Any],
) -> list[Proposal]:
    from hakoniwa_core import autoplan

    builds = plan.get("builds") or []
    if not builds:
        return []
    if sum(1 for p in counted if not p.built) >= autoplan.MAX_SITES:
        return []
    kind, rname = builds[0]
    if not autoplan._materials_ok(island, defs, config, kind):
        return []  # 資材の当てがない: 次の月にまた見る（計画は残す）
    pos = autoplan._site_for(island, defs, config, kind, rname)
    if pos is None:
        builds.pop(0)  # 場所がなくなった（ほかの工事が使った）。次の年の見通しで選び直す
        return []
    builds.pop(0)
    payload: dict[str, Any] = {"facility": kind, "x": pos[0], "y": pos[1]}
    if len(defs.facilities[kind]["recipes"]) > 1:
        payload["recipe"] = rname
    why = gettext(
        "電気の見通し: {years} 年先に要る {target} に、発電の力 {have} では足りないので建てる"
    ).format(years=HORIZON_YEARS, target=_fmt(plan["target"]), have=_fmt(plan["have"]))
    out = [Proposal("build", payload, why, NAME)]
    line = autoplan._power_line(island, defs, pos)
    if line:
        out.append(
            Proposal(
                "build_power_line",
                {"tiles": [list(p) for p in line[:64]]},
                gettext("建てる発電所を送電網につなぐ"),
                NAME,
            )
        )
    road = autoplan._road_order(island, defs, config, pos)
    if road is not None:
        out.append(Proposal(road[0], road[1], gettext("建てる発電所に道路を引く"), NAME))
    memory["building_turn"] = turn
    return out


def _secure_fuel(
    world: WorldState,
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    turn: int,
    counted: list[Plant],
    plan: dict[str, Any],
    memory: dict[str, Any],
    why: str,
) -> list[Proposal]:
    """圏の市場で買う燃料に頼る火力（建った・工事中・計画）の燃料を、長い契約の入札で押さえる。"""
    need: dict[str, int] = {}
    for p in counted:
        if p.source in ("market", "short") and p.fuel:
            need[p.fuel] = need.get(p.fuel, 0) + p.fuel_use
    power = config.get("power.good")
    market = market_goods(island, config)
    for kind, rname in plan.get("builds", []):
        fuel, use = _fuel_of(defs.facilities[kind]["recipes"][rname], power)
        if fuel and fuel in market and not _home_feasible(island, defs, kind, rname):
            need[fuel] = need.get(fuel, 0) + use
    out = []
    tried = memory.setdefault("tenders", {})
    for fuel in sorted(need):
        if out:
            break  # 1 か月に 1 つ（行政力を燃料の入札だけで使わない）
        if _open_tender(world, island.id, fuel) is not None:
            continue
        last = tried.get(fuel, {}).get("turn", -TURNS_PER_YEAR)
        if turn - last < TURNS_PER_YEAR:
            continue  # 燃料ごとに同じ年に出し直さない（流れたら市場の輸入のまま、次の年に出す）
        # 上限の値段は今の燃料の値段（島の市場。無ければ圏の市場）。今の値段で長く押さえる
        # （電気料金は原価で決まる公共料金なので、燃料の値段から電気の採算を逆算しない）
        cap = fuel_price(island, fuel)
        if cap <= 0:
            continue
        quantity = need[fuel] / QUANTITY_SCALE
        payload = {
            "good": fuel,
            "quantity": quantity,
            "turns": HORIZON_YEARS * TURNS_PER_YEAR,
            "cap": cap,
            "deadline": min(3, config.get("trade.tender.max_open_turns")),
            "delivery": "market",
        }
        reason = gettext(
            "{why}: 火力の燃料（{good}）を圏の市場に頼っているので、{years} 年の契約で押さえる"
            "（上限は今の値段 {cap}）"
        ).format(why=why, good=defs.name("goods", fuel), years=HORIZON_YEARS, cap=cap)
        out.append(Proposal("open_tender", payload, reason, NAME))
        tried[fuel] = {"turn": turn, "qty": need[fuel]}
    return out


def fuel_price(island: IslandState, good: str) -> int:
    """燃料の今の値段（1 単位、自国の通貨）: 島の市場の値段。無ければ入っている圏の市場の値段を
    今のレートで（圏の通貨が自国でなければ換えられないので 0）。"""
    price = island.economy.prices.get(good, 0)
    if price > 0:
        return price
    for view in trade_traders.views(island).values():
        if view.get("currency") == island.id and view.get("prices", {}).get(good, 0) > 0:
            return view["prices"][good]
    return 0


def _home_feasible(island: IslandState, defs: Defs, kind: str, rname: str) -> bool:
    from hakoniwa_core import autoplan

    return autoplan._feasible(defs, island, kind, rname)


def _open_tender(world: WorldState, island_id: int, good: str) -> dict[str, Any] | None:
    for t in trade_tenders.tenders(world):
        if t["buyer"] == island_id and t["good"] == good and t["state"] == trade_tenders.OPEN:
            return t
    return None


def _explore(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    counted: list[Plant],
    plan: dict[str, Any],
    why: str,
) -> list[Proposal]:
    """燃料を外に頼るか、足りない分を埋めきれないとき、島に石炭がなく探せるなら石炭を探鉱する。"""
    abroad = any(p.source in ("market", "short", "none") and p.fuel == COAL for p in counted)
    if not (abroad or plan.get("short", 0) > 0):
        return []
    if exploration.problem(island, defs, config, COAL) is not None:
        return []
    site = _explore_site(island, defs, config, COAL)
    if site is None:
        return []
    reason = gettext(
        "{why}: 発電の燃料を外に頼っている（か足りない）ので、島の{good}を探す（探鉱 {turns} か月）"
    ).format(why=why, good=defs.name("goods", COAL), turns=config.get("explore.turns"))
    return [Proposal("explore", {"resource": COAL, "x": site[0], "y": site[1]}, reason, NAME)]


def _explore_site(
    island: IslandState, defs: Defs, config: GameConfig, good: str
) -> tuple[int, int] | None:
    """探鉱隊を置くマス: 資源を掘る施設の建つ地形で置けるマスのうち、首都に近い所。"""
    from hakoniwa_core.geo import within

    capital = island.capital
    if capital is None:
        return None
    terrains = exploration.miner_terrains(defs, good)
    kind = exploration.facility_kind(config)
    for pos in within(island, capital, island.size):
        tile = island.tile(*pos)
        if tile.terrain not in terrains:
            continue
        if fac.placement_problem(defs, island, kind, *pos) is None:
            return pos
    return None


def _fmt(milli: int) -> str:
    return f"{milli / QUANTITY_SCALE:,.0f}"
