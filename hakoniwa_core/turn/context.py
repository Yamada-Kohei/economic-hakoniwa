"""段に渡すもの。"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.registry import Registry
from hakoniwa_core.state import IslandState, WorldState
from hakoniwa_core.turn.relief import NONE, Relief
from hakoniwa_core.turn.rng import make_rng


@dataclass
class StageContext:
    defs: Defs
    config: GameConfig
    registry: Registry
    formulas: dict[str, Callable[..., Any]]
    turn: int  # いま処理しているターン（処理が終わると世界のターン番号がこれになる）
    seed: int
    stage: str
    before: WorldState | None  # 段が始まる前の世界（他の島を読む段だけ）
    relief: Relief = NONE  # 計算し直しで外す所（GT-54。ふつうは空）
    # 今あつかっている命令（国, 命令の番号）。命令を 1 つ取り出すたびに、中身を読む前に置き、1 つ
    # 済むたびに None に戻す。例外で抜けたときは残る（つまずきの記録が、どの命令だったかを読む）
    handling: tuple[int, int | None] | None = None

    def each_request(
        self, island_id: int, requests: Iterable[tuple[dict[str, Any], int | None]]
    ) -> Iterator[tuple[dict[str, Any], int | None]]:
        """国の申し送り（orders.take_deferred）を 1 つずつ渡す。渡している間は、その命令の印
        （handling）を付けておく。"""
        for req, order_id in requests:
            self.handling = (island_id, order_id)
            yield req, order_id
            self.handling = None

    def rng(self, island_id: int | None = None) -> random.Random:
        """この段・この島の乱数。島ごとの段では自分の島の番号を渡す。"""
        return make_rng(self.seed, self.turn, self.stage, island_id)

    def other_island(self, island_id: int) -> IslandState:
        """他の島の、段が始まる前の写し。読むだけにすること。"""
        if self.before is None:
            raise RuntimeError(
                f"段 {self.stage} が他の島を読むには reads_other_islands = True にしてください"
            )
        return self.before.islands[island_id]

    def formula(self, name: str) -> Callable[..., Any]:
        return self.formulas[name]
