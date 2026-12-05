"""森の伐採（開墾）: 森のマスを切り開いて平地にする命令と段（設計書 08 IN-44）。数は game.yaml の
clearing と、施設の定義 forest_clearing（packs/base/data/facilities.yaml。現実の開墾から）。

- 命令 clear_forest: 何も建っていない森のマスに、伐採の現場（国の工事）を置く。工事は建設の命令と
  同じに進む（人手は雇用の段で雇い、燃料と機械は国の倉庫から先に使って足りない分を市場で買い、
  賃金と資材は国庫の公共事業費から払う）。行政力は 1。
- 段 clearing（市場の段の後。その月の賃金と資材を払ってから取り除くため）: 工事の進んだ分だけ
  木材を国の倉庫に入れる。木材の量は、林業場（clearing.timber_from）の働き手 1 人・1 か月の産出に、
  現場の人手（人・月）を掛けた分（現実の開墾も、運び出せない木の多くはその場で燃やす）。工事が
  済んだら、マスを平地（clearing.to）にして現場を取り除く。働いていた人は工事が済んだときと同じく
  次の月に職を探す（解雇の手当はない）。
- やめるときは取り壊しの命令（払ったお金は戻らず、マスは森のまま。出た木材は倉庫に残る）。
- 平地になったマスの肥沃度は書かない（1 のまま。nature.py）。森が減ると、近くの水力発電所に
  集まる水は森の分から平地の分に減り、陸の部隊の動きと守りも平地の数になる。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.modules import construction
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import Facility, IslandState, LogEntry
from hakoniwa_core.turn.context import StageContext

# 現場の ext: 木材を倉庫に入れ終えた工事の進み（1000 分の 1 ターン）
TIMBER_DONE = "timber_progress"


def site_kind(config: GameConfig) -> str:
    return config.get("clearing.facility")


def is_site(config: GameConfig, f: Facility) -> bool:
    return f.kind == site_kind(config)


def timber_total(defs: Defs, config: GameConfig, f: Facility) -> dict[str, int]:
    """現場 f の工事全体で出る木材（財 → 1000 分の 1 単位）。林業場の働き手 1 人・1 か月の産出 ×
    現場の人手 × 工期（体制で工期が変わった工事は、その分だけ人・月が増える）。"""
    source = config.get("clearing.timber_from")
    if source not in defs.facilities:
        return {}
    workers = fac.workers_needed(defs, source)
    if workers <= 0:
        return {}
    labor = defs.facilities[f.kind]["construction"].get("labor", 0)
    months = fac.total_progress(defs, f)  # 1000 分の 1 ターン
    outputs = defs.facilities[source]["recipes"]["default"]["outputs"]
    return {
        good: qty * labor * months // (workers * fac.FULL)
        for good, qty in sorted(outputs.items())
        if good in defs.goods
    }


def problem(
    island: IslandState, defs: Defs, config: GameConfig, x: int, y: int
) -> tuple[str, dict[str, Any]] | None:
    """(x, y) の森を切り開けないときは (理由, 引数)。"""
    if not island.in_bounds(x, y):
        return ("reason_out_of_bounds", {})
    terrain = island.tile(x, y).terrain
    if terrain != config.get("clearing.from"):
        return ("reason_clear_not_forest", {"terrain": terrain})
    return fac.placement_problem(defs, island, site_kind(config), x, y)


def check_clear(
    island: IslandState, payload: dict[str, Any], defs: Defs, config: GameConfig
) -> None:
    found = problem(island, defs, config, payload["x"], payload["y"])
    if found is not None:
        raise OrderFailed(found[0], **found[1])


def clear_forest(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    check_clear(island, payload, ctx.defs, ctx.config)
    x, y = payload["x"], payload["y"]
    construction.build(island, {"facility": site_kind(ctx.config), "x": x, "y": y}, ctx)
    if island.log and island.log[-1].kind == "construction_started":
        island.log.pop()  # 「伐採の現場の建設を始めました」でなく、伐採の文にする
    island.log.append(LogEntry("clearing_started", {"x": x, "y": y}))


class Clearing(IslandStage):
    """伐採の現場の木材と、済んだ現場を平地にする。"""

    name = "clearing"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        for f in [f for f in island.facilities if is_site(ctx.config, f)]:
            total = fac.total_progress(ctx.defs, f)
            done = min(f.progress, total)
            before = min(f.ext.get(TIMBER_DONE, 0), done)
            timber = timber_total(ctx.defs, ctx.config, f)
            for good, qty in timber.items():
                got = qty * done // total - qty * before // total
                stock.add(island.warehouse, good, got, ctx.turn, ctx.defs.goods)
            f.ext[TIMBER_DONE] = done
            if done >= total:
                self._finish(island, f, ctx, timber)

    @staticmethod
    def _finish(
        island: IslandState, f: Facility, ctx: StageContext, timber: dict[str, int]
    ) -> None:
        tile = island.tile(f.x, f.y)
        tile.terrain = ctx.config.get("clearing.to")
        f.workers = 0  # 工事が済んだ人は、建設が済んだときと同じく次の月に職を探す（手当はない）
        construction.remove(island, f, ctx)  # 使い残しの資材は国の倉庫へ
        good, qty = next(iter(timber.items()), ("", 0))
        args: dict[str, Any] = {"x": f.x, "y": f.y}
        if good:
            args.update({"good": good, "amount": qty / 1000})
        island.log.append(LogEntry("forest_cleared" if good else "forest_cleared_bare", args))


def register(registry: Registry) -> None:
    registry.add_order(
        OrderHandler("clear_forest", execute=clear_forest, check_settings=check_clear)
    )
    registry.add_stage(Clearing())
