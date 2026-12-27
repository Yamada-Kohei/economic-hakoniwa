"""ターンの計算がつまずいたときに、どこを外して計算し直すか（GT-54。設計書 12 確かめ方
「つまずいたターンの守り」）。

段は StageContext.relief を見て、外す命令・国・段を飛ばす。ふつうのターンは空（NONE）で、何も
変わらない。外す所を決めて計算し直す輪は rerun.py、通った後の始末（期日・ログ・記録）は
aftercare.py。
"""

from __future__ import annotations

import traceback
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any, NamedTuple

from hakoniwa_core.state import IslandState

# 守りで失敗にした命令のわけ（messages の名前。GT-57）
CALC_ERROR = "reason_calc_error"  # つまずいた命令と、つまずいた国のこの月の命令
CALC_REST = "reason_calc_rest"  # 渡した先の段か、その国の貿易が、ひと月休み
PARTNER_REST = "reason_partner_rest"  # 相手の国の貿易が、ひと月休み
REASONS = (CALC_ERROR, CALC_REST, PARTNER_REST)

TRADE = "trade"  # 国を 1 つずつ外して回せる世界の段（ほかの世界の段は、段ごと閉じる）
SUSPECTS = 3  # 例外の記録から拾う、つまずいたときに扱っていた国の数

_ROOT = Path(__file__).resolve().parents[2]
_ENGINE = "hakoniwa_core.turn.engine"  # 段を呼ぶ所。ここより外は、扱っていた国を拾わない


class Step(NamedTuple):
    """外す手 1 つ。kind は Relief の項目の名前、what はそこへ足す命令・国・段。"""

    kind: str
    what: frozenset[Any]


@dataclass(frozen=True)
class Relief:
    order: frozenset[tuple[int, int]] = frozenset()  # 失敗にする命令（国, 命令の番号）
    orders: frozenset[int] = frozenset()  # この月の命令を全部失敗にする国
    no_trade: frozenset[int] = frozenset()  # 貿易だけ、ひと月休む国
    resting: frozenset[int] = frozenset()  # ひと月休む国
    handed: frozenset[str] = frozenset()  # 渡された命令を全部失敗にする世界の段
    closed: frozenset[str] = frozenset()  # ひと月閉じる世界の段

    def __str__(self) -> str:
        """外す所だけを並べた文（管理者のログ用）。"""
        what = {f.name: sorted(getattr(self, f.name)) for f in fields(self)}
        return "・".join(f"{name} {items}" for name, items in what.items() if items)

    @property
    def outside(self) -> frozenset[int]:
        """貿易から外す国（貿易だけ休む国と、ひと月休む国）。"""
        return self.no_trade | self.resting

    def add(self, step: Step) -> Relief:
        """手 1 つを足す。貿易の段を閉じるか、その国をひと月休ませるなら、貿易だけを休ませる手は
        要らないので外す（休ませる国の数に入れず、知らせも 2 重に書かない）。"""
        more = replace(self, **{step.kind: getattr(self, step.kind) | step.what})
        left = frozenset() if TRADE in more.closed else more.no_trade - more.resting
        return replace(more, no_trade=left)

    def has(self, step: Step) -> bool:
        """この手が、もう入っているか。"""
        return self.add(step) == self

    def fails(self, island_id: int, order_id: int) -> bool:
        """この命令を、実行せずに失敗にするか。"""
        return island_id in self.orders or (island_id, order_id) in self.order


NONE = Relief()


@dataclass(frozen=True)
class Fault:
    """つまずき 1 つ。例外そのものは持たない（途中まで動いた世界を、つかんだままにしないため）。"""

    stage: str  # 落ちた段
    island: int | None  # 国ごとの段なら落ちた国。世界の段なら None
    error: str  # 例外の種類
    where: str  # 落ちた行（ファイル:行）
    text: str  # 例外の文
    suspects: tuple[int, ...] = ()  # 落ちたときに扱っていた国（近い順）
    order: tuple[int, int] | None = None  # 落ちたときに扱っていた命令（国, 命令の番号）
    queued: bool = False  # 世界の段なら、渡された命令があったか
    trace: str = ""  # 例外の全文（管理者のログ用）


class Stumbled(Exception):
    """計算し直しの間の計算が落ちた。どこで落ちたかだけを持つ。"""

    def __init__(self, faults: list[Fault]):
        super().__init__("・".join(f"{f.stage} {f.error}" for f in faults))
        self.faults = faults


def fault_of(
    error: Exception,
    stage: str,
    island: int | None = None,
    handling: tuple[int, int | None] | None = None,
    queued: bool = False,
) -> Fault:
    """例外から、つまずきの記録を作る。handling は StageContext.handling。"""
    frames = [f for f, _ in traceback.walk_tb(error.__traceback__)]
    order = None
    if handling is not None and handling[1] is not None:
        order = (handling[0], handling[1])
    if island is not None:
        suspects = [island]
    else:
        suspects = _in_hand(frames, first=handling[0] if handling is not None else None)
    return Fault(
        stage=stage,
        island=island,
        error=type(error).__name__,
        where=_where(error),
        text=str(error)[:300],
        suspects=tuple(suspects),
        order=order,
        queued=queued,
        trace="".join(traceback.format_exception(error)),
    )


def _in_hand(frames: list[Any], first: int | None) -> list[int]:
    """落ちた関数から外へ向かって、手に持っていた国を拾う（世界の段の、扱っていた国）。"""
    found = [] if first is None else [first]
    for frame in reversed(frames):
        if frame.f_globals.get("__name__") == _ENGINE:
            break
        for name in frame.f_code.co_varnames:
            value = frame.f_locals.get(name)
            if isinstance(value, IslandState) and value.id not in found:
                found.append(value.id)
    return found[:SUSPECTS]


def _where(error: Exception) -> str:
    """落ちた行。ゲームのコードの中で、いちばん内側の行。"""
    calls = traceback.extract_tb(error.__traceback__)
    ours = [c for c in calls if Path(c.filename).is_relative_to(_ROOT / "hakoniwa_core")]
    ours = ours or [c for c in calls if Path(c.filename).is_relative_to(_ROOT)] or calls
    if not ours:
        return "?"
    path = Path(ours[-1].filename)
    name = path.relative_to(_ROOT).as_posix() if path.is_relative_to(_ROOT) else path.name
    return f"{name}:{ours[-1].lineno}"
