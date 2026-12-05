"""NPC ユーザーの頭の入口: 世界と島を見て、島ごとの命令・新しい覚え・理由を返す。

置き場（Steam の一人用・サーバー・測りの場面）は plan_world を呼び、返った命令を遊ぶ人と同じ
命令の列に入れ、覚えを島の ext[MEMORY_KEY] に保存します。ここは世界の状態を書き換えません
（標準の計画を呼ぶ係は、写しの上で呼ぶ）。
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.npc.calendar import Calendar
from hakoniwa_core.state import WorldState

MEMORY_KEY = "npc"  # island.ext: NPC ユーザーの覚え
MEMORY_VERSION = 1  # 覚えの形の版（形を変えたら上げ、古い覚えは読み替えるか捨てる）


@dataclass(frozen=True)
class Proposal:
    """係が出す命令の候補 1 つ。reason は遊ぶ人に見せられる 1 行（公電・声明・月報に使う）。"""

    kind: str
    payload: dict[str, Any]
    reason: str
    ministry: str


@dataclass
class IslandPlan:
    """島 1 つのこの月の結果。"""

    orders: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)  # orders と同じ並び
    memory: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Context:
    """係に渡す物。world は今は世界の状態をそのまま渡す（政府の目の口。遊ぶ人に見える物だけに
    絞るのは後の段で、係はここ以外から状態を読まない）。memory は島ごとの覚えの写しで、係が書き
    換えてよい（plan_world が返す）。"""

    world: WorldState
    defs: Defs
    config: GameConfig
    calendar: Calendar
    npc: frozenset[int]  # この世界の NPC ユーザーの島
    memory: dict[int, dict[str, Any]]


# 係: Context から {島: 候補の並び} を返す。世界ぜんぶを 1 度に見る係（貿易圏・戦争）もあるので、
# 島ごとでなく世界ごとに呼ぶ
Ministry = Callable[[Context], dict[int, list[Proposal]]]


def plan_world(
    world: WorldState,
    npc: Iterable[int],
    defs: Defs,
    config: GameConfig,
    turn: int | None = None,
    persona: str | None = None,
) -> dict[int, IslandPlan]:
    """NPC ユーザーの島 npc に、ターン turn（既定は次のターン）の命令を並べる。persona は覚えの
    無い島（初めての月・版の違う覚え）に付ける性格（既定は標準。Steam の一人用は "steam"）。"""
    from hakoniwa_core.npc.personas import persona_of

    turn = world.turn + 1 if turn is None else turn
    ids = frozenset(i for i in npc if i in world.islands and world.islands[i].has_economy)
    memory = {i: _memory_of(world.islands[i].ext.get(MEMORY_KEY), persona) for i in sorted(ids)}
    ctx = Context(world, defs, config, Calendar(turn), ids, memory)
    plans = {i: IslandPlan() for i in sorted(ids)}
    # 性格ごとに係の並びが違う。同じ性格の島はまとめて 1 度呼ぶ（貿易圏の係は世界を見るため）
    groups: dict[str, set[int]] = {}
    for i in sorted(ids):
        groups.setdefault(persona_of(memory[i]).name, set()).add(i)
    from hakoniwa_core.npc.personas import PERSONAS

    for name in sorted(groups):
        members = frozenset(groups[name])
        sub = Context(world, defs, config, ctx.calendar, members, memory)
        for ministry in PERSONAS[name].ministries:
            for i, proposals in ministry(sub).items():
                if i not in members:
                    continue
                for p in proposals:
                    plans[i].orders.append((p.kind, copy.deepcopy(p.payload)))
                    plans[i].reasons.append(p.reason)
    for i in plans:
        memory[i]["last_turn"] = turn
        plans[i].memory = memory[i]
    return plans


def _memory_of(stored: Any, persona: str | None = None) -> dict[str, Any]:
    """島の ext の覚えの写し。無いか版が違えば、初めの覚え（性格は persona、既定は標準）。"""
    if isinstance(stored, dict) and stored.get("version") == MEMORY_VERSION:
        return copy.deepcopy(stored)
    from hakoniwa_core.npc.personas import STANDARD

    return {"version": MEMORY_VERSION, "persona": persona or STANDARD}
