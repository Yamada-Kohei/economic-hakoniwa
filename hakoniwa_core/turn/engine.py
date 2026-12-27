"""ターン処理の進行役。段を game.yaml の stages: の順に呼ぶだけです。"""

from __future__ import annotations

import copy
import importlib
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.orders import fail_deferred, take_deferred
from hakoniwa_core.registry import IslandStage, Registry, Stage, WorldStage
from hakoniwa_core.state import LogEntry, WorldState
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.turn.relief import CALC_REST, NONE, TRADE, Relief, Stumbled, fault_of


class EngineError(Exception):
    pass


@dataclass
class TurnReport:
    turn: int
    seconds: dict[str, float] = field(default_factory=dict)  # 段ごとにかかった時間

    @property
    def total_seconds(self) -> float:
        return sum(self.seconds.values())


class Engine:
    def __init__(self, defs: Defs, config: GameConfig, registry: Registry):
        self.defs = defs
        self.config = config
        self.registry = registry
        registry.config = config
        self.stages: list[Stage] = []
        for name in config.stages:
            if name not in registry.stages:
                raise EngineError(
                    f"game.yaml の stages にある段 {name} はどのモジュールにもありません"
                )
            self.stages.append(registry.stages[name])
        self.formulas = _resolve_formulas(registry, config)
        missing = sorted(set(defs.orders) - set(registry.orders))
        if missing:
            raise EngineError(f"処理する関数がない命令があります: {', '.join(missing)}")
        problems = [p for check in registry.checks for p in check(defs, config)]
        if problems:
            raise EngineError("定義データか設定が足りません: " + " / ".join(problems))

    def run_turn(self, world: WorldState, relief: Relief | None = None) -> TurnReport:
        """世界を1ターン進める。world をその場で書き換える。

        途中で例外が出たときの world は中途半端なので使わないこと
        （サーバーは保存せず、ターンも進めない）。

        例外は島ごとに分けて飛ばさず、そこで止める（設計書 12 確かめ方「例外が出たターン」）。
        市場・貿易・為替・送金は島をまたぐので、1つの島の段だけ飛ばすと相手の島の帳簿と合わなくなり、
        食い違ったまま進んでしまう。

        サーバーのターン更新は、つまずいた所を初めから外して計算し直す（GT-54。rerun.py）。そのとき
        だけ relief（外す所。初めの 1 回は空）を渡す。渡すと、例外の代わりに Stumbled（どこで
        落ちたか）を投げる。国ごとの段では、残りの国もその段だけは続けて回し、落ちる国を全部見つけて
        から止める。
        """
        turn = world.turn + 1
        report = TurnReport(turn=turn)
        for island in world.islands.values():
            island.log.clear()
            island.stats.clear()
            island.scratch.clear()
            island.journal.clear()
            island.trades.clear()
            island.markets.clear()
            island.books.clear()
            # 記録の段の帳簿の確かめで、前のターンの残高として使う
            island.scratch["opening_accounts"] = dict(island.accounts)
        for stage in self.stages:
            started = time.perf_counter()
            if isinstance(stage, IslandStage):
                self._run_island_stage(stage, world, turn, relief)
            else:
                self._run_world_stage(stage, world, turn, relief)
            report.seconds[stage.name] = time.perf_counter() - started
        world.turn = turn
        return report

    def _context(
        self, stage: Stage, world: WorldState, turn: int, before: Any, relief: Relief | None = None
    ) -> StageContext:
        return StageContext(
            defs=self.defs,
            config=self.config,
            registry=self.registry,
            formulas=self.formulas,
            turn=turn,
            seed=world.seed,
            stage=stage.name,
            before=before,
            relief=relief or NONE,
        )

    def _run_island_stage(
        self, stage: IslandStage, world: WorldState, turn: int, relief: Relief | None = None
    ) -> None:
        before = copy.deepcopy(world) if stage.reads_other_islands else None
        ctx = self._context(stage, world, turn, before, relief)
        faults = []
        for island_id in world.island_ids():
            run = stage.rest_island if island_id in ctx.relief.resting else stage.run_island
            try:
                run(world.islands[island_id], ctx)
            except Exception as e:
                if relief is None:
                    raise
                faults.append(fault_of(e, stage.name, island_id, ctx.handling))
                ctx.handling = None
        if faults:
            raise Stumbled(faults)

    def _run_world_stage(
        self, stage: WorldStage, world: WorldState, turn: int, relief: Relief | None = None
    ) -> None:
        ctx = self._context(stage, world, turn, world, relief)
        queued = False
        fault = None
        try:
            queued = relief is not None and self._turn_away(stage, world, relief)
            if stage.name in ctx.relief.closed:
                return
            ids = world.island_ids()
            requests = {i: stage.collect(world.islands[i], ctx) for i in ids}
            results = stage.resolve(requests, ctx)
            ctx.before = None
            for i in ids:
                stage.apply(world.islands[i], results.get(i), ctx)
        except Exception as e:
            if relief is None:
                raise
            fault = fault_of(e, stage.name, handling=ctx.handling, queued=queued)
        if fault is not None:
            raise Stumbled([fault])

    @staticmethod
    def _turn_away(stage: WorldStage, world: WorldState, relief: Relief) -> bool:
        """閉じた段に渡された命令と、貿易から外した国の貿易の命令を、失敗にする（待ちに戻すと、
        つまずきの元の命令が、次の月にも同じ段を落とす）。残った命令があるかを返す。"""
        if stage.requests is None:
            return False
        whole = stage.name in relief.closed or stage.name in relief.handed
        for i in world.island_ids():
            if whole or (stage.name == TRADE and i in relief.outside):
                island = world.islands[i]
                for req, order_id in take_deferred(island, stage.requests):
                    fail_deferred(island, order_id, CALC_REST)
                    args = {"order": req["kind"], "reason": CALC_REST}
                    island.log.append(LogEntry(stage.refused_log(req["kind"]), args))
        return any(world.islands[i].scratch.get(stage.requests) for i in world.islands)


def _resolve_formulas(registry: Registry, config: GameConfig) -> dict[str, Callable[..., Any]]:
    formulas = dict(registry.formulas)
    for name, target in config.formulas.items():
        if name not in formulas:
            raise EngineError(
                f"game.yaml の formulas にある式 {name} はどのモジュールにもありません"
            )
        module_name, _, attr = target.partition(":")
        try:
            formulas[name] = getattr(importlib.import_module(module_name), attr)
        except (ImportError, AttributeError) as e:
            raise EngineError(f"式 {name} の差し替え先 {target} を読み込めません: {e}") from e
    return formulas
