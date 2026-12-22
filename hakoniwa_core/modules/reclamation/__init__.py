"""浅瀬の埋め立て: 陸に接した浅瀬を埋め立てて平地にする命令と段（W-293、設計書 08 IN-45）。
数は game.yaml の reclamation と、施設の定義 reclamation_site（packs/base/data/facilities.yaml）。

- 命令 reclaim: 陸に上下左右で接した、何も建っていない浅瀬（地形の定義に reclaimable の
  あるマス）に、埋め立ての現場（国の工事）を置く。工事は建設の命令と同じに進む（人手は雇用の
  段で雇い、資材は国の倉庫から先に使って足りない分を市場で買い、賃金と資材は国庫の公共
  事業費から払う）。行政力は 1。
- 港・漁港・造船所・軍港（定義に coastal のある施設。工事中を含む）の上下左右の海が、
  埋め立てるマスだけになる埋め立ては断る（海に出られなくなる）。海のマスは埋め立てられない。
- 段 reclamation（市場の段の後。その月の賃金と資材を払ってから取り除くため）: 工事が
  済んだら、マスを平地（reclamation.to）にし、肥沃度を reclamation.fertility にして、現場を
  取り除く。働いていた人は工事が済んだときと同じく次の月に職を探す（解雇の手当はない）。
- やめるときは取り壊しの命令（払ったお金は戻らず、マスは浅瀬のまま）。
- 埋め立てた後は、隣の浅瀬も陸に接するので続けて埋め立てられる。沖の海（浅瀬でない
  マス）は埋め立てられないので、島が広がるのは浅瀬の分まで。
"""

from __future__ import annotations

from typing import Any, NamedTuple

from hakoniwa_core import facilities as fac
from hakoniwa_core import geo, nature
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import debt, freight
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.modules import construction
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import Facility, IslandState, LogEntry
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import money_of

Pos = tuple[int, int]


class Estimate(NamedTuple):
    """埋め立て 1 マスの見積もり（今の島の値段と平均賃金で）。"""

    turns: float  # 全力の工期（体制で工期の変わる国の工事はその分）
    labor: int  # 1 ターンの人手
    materials: dict[str, int]  # 資材（1000 分の 1 単位）
    cost: int  # 賃金（人手 × 工期 × 平均賃金）と資材（今の値段）の合計
    gdp: int  # 島の年の GDP（直近 12 ターン）


def site_kind(config: GameConfig) -> str:
    return config.get("reclamation.facility")


def is_site(config: GameConfig, f: Facility) -> bool:
    return f.kind == site_kind(config)


def reclaimable(defs: Defs, terrain: str) -> bool:
    """埋め立てられる地形か（terrain.yaml の reclaimable）。"""
    return bool(defs.terrain.get(terrain, {}).get("reclaimable"))


def _is_land(defs: Defs, terrain: str) -> bool:
    return fac.is_land(defs, terrain)


def cut_off(island: IslandState, defs: Defs, pos: Pos) -> Facility | None:
    """pos を陸にすると海に出られなくなる施設（上下左右の海が pos だけの、定義に coastal のある
    施設。工事中を含む）。なければ None。ほかの埋め立ての現場のある浅瀬は、済めば陸になるので海に
    数えない（fac.open_water。ネオンの見直し #9629: 2 マスを並べて埋め立てると、どちらの命令の
    ときも相手のマスが海に見えて通り、両方済むと港が海を失っていた）。"""
    for near in geo.neighbors4(island, pos):
        f = island.facility_at(*near)
        if f is None or not defs.facilities.get(f.kind, {}).get("coastal"):
            continue
        water = [p for p in geo.neighbors4(island, near) if fac.open_water(defs, island, p)]
        if water == [pos]:
            return f
    return None


def problem(
    island: IslandState, defs: Defs, config: GameConfig, x: int, y: int
) -> tuple[str, dict[str, Any]] | None:
    """(x, y) の浅瀬を埋め立てられないときは (理由, 引数)。"""
    if not island.in_bounds(x, y):
        return ("reason_out_of_bounds", {})
    terrain = island.tile(x, y).terrain
    if not reclaimable(defs, terrain):
        return ("reason_reclaim_not_shallows", {"terrain": terrain})
    if not any(_is_land(defs, island.tile(*p).terrain) for p in geo.neighbors4(island, (x, y))):
        return ("reason_reclaim_not_coast", {})
    found = fac.placement_problem(defs, island, site_kind(config), x, y)
    if found is not None:
        return found
    harbor = cut_off(island, defs, (x, y))
    if harbor is not None:
        return (
            "reason_reclaim_cuts_harbor",
            {"facility": harbor.kind, "fx": harbor.x, "fy": harbor.y},
        )
    return None


def estimate(island: IslandState, defs: Defs, config: GameConfig) -> Estimate:
    """埋め立て 1 マスの工期・人手・資材と、今の値段で数えた費用（確かめの文と画面の見込み）。"""
    spec = defs.facilities[site_kind(config)]["construction"]
    turns = spec["turns"] * planning.build_factor(island, defs)
    materials = dict(spec.get("materials", {}))
    prices = island.economy.prices
    # 賃金は工事の作業員に払う額（雇用の段の _site_wage と同じ: 平均賃金、最低賃金より下げない）
    wage = max(
        island.economy.average_wage or config.get("labor.initial_wage"),
        island.policy.minimum_wage,
    )
    wages = round(spec.get("labor", 0) * turns * wage)
    goods = sum(money_of(prices.get(g, 0), q) for g, q in sorted(materials.items()))
    return Estimate(
        turns, spec.get("labor", 0), materials, wages + goods, debt.annual_gdp(island.economy)
    )


def check_reclaim(
    island: IslandState, payload: dict[str, Any], defs: Defs, config: GameConfig
) -> None:
    found = problem(island, defs, config, payload["x"], payload["y"])
    if found is not None:
        raise OrderFailed(found[0], **found[1])


def reclaim(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    check_reclaim(island, payload, ctx.defs, ctx.config)
    x, y = payload["x"], payload["y"]
    construction.build(island, {"facility": site_kind(ctx.config), "x": x, "y": y}, ctx)
    # 現場のマスは運賃の道の重みに入る（freight._weights）。同じターンの前の命令（立ち退きの運賃
    # など）が作った道と率を捨てる（ネオンの確かめ #9646）
    freight.forget(island)
    if island.log and island.log[-1].kind == "construction_started":
        island.log.pop()  # 「埋め立ての現場の建設を始めました」でなく、埋め立ての文にする
    island.log.append(LogEntry("reclamation_started", {"x": x, "y": y}))


class Reclamation(IslandStage):
    """済んだ埋め立ての現場のマスを平地にする。"""

    name = "reclamation"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        for f in [f for f in island.facilities if is_site(ctx.config, f)]:
            if f.progress >= fac.total_progress(ctx.defs, f):
                self._finish(island, f, ctx)

    @staticmethod
    def _finish(island: IslandState, f: Facility, ctx: StageContext) -> None:
        tile = island.tile(f.x, f.y)
        tile.terrain = ctx.config.get("reclamation.to")
        tile.ext[nature.FERTILITY] = round(ctx.config.get("reclamation.fertility") * nature.FULL)
        f.workers = 0  # 工事が済んだ人は、建設が済んだときと同じく次の月に職を探す（手当はない）
        construction.remove(island, f, ctx)  # 使い残しの資材は国の倉庫へ
        freight.forget(island)  # マスの地形と施設が変わったので、運賃の道と率を計算し直す
        island.log.append(LogEntry("reclaimed", {"x": f.x, "y": f.y}))


def register(registry: Registry) -> None:
    registry.add_order(OrderHandler("reclaim", execute=reclaim, check_settings=check_reclaim))
    registry.add_stage(Reclamation())
