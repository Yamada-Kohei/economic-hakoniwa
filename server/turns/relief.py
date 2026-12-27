"""つまずいたターンの守りの、サーバーの側（GT-54〜GT-57。設計書 12 確かめ方「つまずいたターンの
守り」）。

計算し直しの輪は hakoniwa_core/turn/rerun.py。ここは、計算の側が知らない物を受け持つ: あと何回
計算できるか（Clock）、通った世界に保存できない値がないか（unsavable）、ひと月休んだ国の記録を前の月の
分で補うこと（fill_rested）、管理者に知らせる文（Report）。
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, is_dataclass
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.state import FacilityBook, IslandState, MarketRecord, WorldState
from hakoniwa_core.turn import aftercare, rerun
from hakoniwa_core.turn.engine import Engine, TurnReport
from hakoniwa_core.turn.relief import NONE, Fault, Relief
from server.economy import models as em
from server.world import models as m

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Report:
    """守りを使って進めたターンの、管理者への知らせ。"""

    title: str  # メールの題。同じ所で続けて動いたときと、段を全部閉じたときは、題で分かる
    line: str  # 題の後に、外した所とつまずきを続けた 1 行（命令 run_turn の最後の行）
    faults: tuple[str, ...]  # つまずきを、起きた順に


def advance(
    engine: Engine, make: Callable[[], WorldState], started: float
) -> tuple[WorldState, TurnReport, Report | None]:
    """世界を 1 ターン進める。つまずいたら、そこを外して計算し直す（通らなければ rerun.GaveUp）。

    make は、ターンの前の世界を呼ぶたびに新しく作る。started は更新を始めた時刻（time.monotonic）。
    守りが動かなければ、知らせは None。"""
    clock = Clock(engine.config, started)

    def make_timed() -> WorldState:
        clock.begin()
        return make()

    outcome = rerun.run(engine, make_timed, clock.tries_left, unsavable, _log_fault)
    if outcome.relief == NONE:
        return outcome.world, outcome.report, None
    record = aftercare.settle(engine, outcome)
    fill_rested(outcome.world, record["resting"])
    report = _report(engine, outcome.world, record, outcome.faults)
    logger.error("%s", report.line)
    return outcome.world, outcome.report, report


class Clock:
    """あと何回計算できるか。回数の限りと、更新を始めてからの時間の限り（turn.relief）の少ないほう。
    次の 1 回は、それまでで一番長かった計算と同じだけかかるとみる。"""

    def __init__(self, config: GameConfig, started: float) -> None:
        self.tries = config.get("turn.relief.max_tries")
        self.end = started + config.get("turn.relief.max_minutes") * 60
        self.began = started
        self.longest = 0.0

    def begin(self) -> None:
        self.tries -= 1
        self.began = time.monotonic()

    def tries_left(self) -> int:
        now = time.monotonic()
        self.longest = max(self.longest, now - self.began)
        return min(self.tries, int(max(0.0, self.end - now) / max(self.longest, 0.001)))


# --- 保存できない値 ---------------------------------------------------------------------------


def unsavable(state: WorldState) -> list[Fault]:
    """JSON の列に書けない値（NaN・無限大など）と、NaN の統計を探す。国の値ならその国の帳簿の確かめ
    で、世界の値なら世界の確かめで落ちたのと同じに扱う（GT-55）。

    統計（StatRecord）は小数の列なので、無限大は書ける（収入が 0 の国の国債の重さ bonds.burden は、
    ふだんでも無限大になる）。"""
    faults = []
    for island in state.islands.values():
        # ふつうは何もないので、まとめて 1 度だけ見る
        if _why_not_json([value for _, value in _json_columns(island)]):
            for name, value in _json_columns(island):
                if why := _why_not_json(value):
                    faults.append(_fault("records", island.id, name, why))
                    break
        else:
            bad = next((k for k, v in island.stats.items() if v != v), None)
            if bad is not None:
                faults.append(_fault("records", island.id, "stats", f"統計 {bad} が NaN"))
    if not faults and (why := _why_not_json(state.ext)):
        faults.append(_fault("trade_check", None, "world.ext", why))
    return faults


def _fault(stage: str, island: int | None, where: str, why: str) -> Fault:
    text = f"保存できない値（{where}）: {why}"
    return Fault(stage, island, "Unsavable", where, text, () if island is None else (island,))


def _json_columns(island: IslandState) -> Iterator[tuple[str, Any]]:
    """JSON の列に書く値（列の名前, 値）。server/world/repository.py が書く物の全部。"""
    for name in ("resources", "regime", "names", "economy", "policy", "ext"):
        yield f"Island.{name}", getattr(island, name)
    yield "Tile.infra", [t.infra for t in island.tiles]
    yield "Tile.ext", [t.ext for t in island.tiles]
    yield "Facility.economy", [f.economy for f in island.facilities]
    yield "Facility.ext", [f.ext for f in island.facilities]
    yield "Order.reason_args", [o.reason_args for o in island.orders]
    yield "TurnLog.args", [e.args for e in island.log]
    yield "MarketRecord.buyers", [r.buyers for r in island.markets]
    yield "MarketRecord.sellers", [r.sellers for r in island.markets]
    yield "FacilityBook.items", [b.items for b in island.books]


def _why_not_json(value: Any) -> str:
    """DB の JSON の列に書けないわけ（書けるなら空）。"""
    try:
        json.dumps(value, allow_nan=False, default=_as_dict)
    except (TypeError, ValueError) as e:
        return str(e)
    return ""


def _as_dict(value: Any) -> Any:
    """経済の状態や政策の dataclass は、保存するときに dict になる。"""
    if is_dataclass(value) and not isinstance(value, type):
        return vars(value)
    raise TypeError(f"JSON に書けない型: {type(value).__name__}")


# --- 前の月の記録で補う -----------------------------------------------------------------------


def fill_rested(state: WorldState, resting: Iterable[int]) -> None:
    """ひと月休んだ国の統計・市場の記録・施設の帳簿を、保存してある前の月の分で補う。"""
    for island_id in resting:
        last = {"island_id": island_id, "turn": state.turn - 1}
        markets = em.MarketRecord.objects.filter(**last).order_by("id")
        books = em.FacilityBook.objects.filter(**last).order_by("id")
        aftercare.carry(
            state.islands[island_id],
            dict(m.StatRecord.objects.filter(**last).values_list("name", "value")),
            [MarketRecord(**row) for row in markets.values(*MarketRecord.__dataclass_fields__)],
            [FacilityBook(**row) for row in books.values(*FacilityBook.__dataclass_fields__)],
        )


# --- 知らせ -----------------------------------------------------------------------------------


def _log_fault(fault: Fault, relief: Relief) -> None:
    before = "" if relief == NONE else f"、{relief} を外した計算で"
    logger.error("ターンの計算がつまずきました（%s%s）\n%s", _spot(fault), before, fault.trace)


def _spot(fault: Fault) -> str:
    who = "" if fault.island is None else f"、国 {fault.island}"
    return f"段 {fault.stage}{who}、{fault.error}、{fault.where}: {fault.text}"


def _report(
    engine: Engine, state: WorldState, record: Mapping[str, Any], faults: Iterable[Fault]
) -> Report:
    text = _Text(engine.defs, state)
    left_out = [
        f"{label}: {text.join(show, record[name])}"
        for name, label, show in (
            ("closed", "全部の国で休んだ段", text.stage),
            ("resting", "ひと月休んだ国", text.island),
            ("no_trade", "貿易だけ休んだ国", text.island),
            ("handed", "渡された命令を全部失敗にした段", text.stage),
            ("orders", "この月の命令を全部失敗にした国", text.island),
            ("order", "失敗にした命令", text.order),
        )
        if record[name]
    ]
    marks = []
    moving = {s.name for s in engine.stages if getattr(s, "moves", False)}
    if moving and moving <= set(record["closed"]):
        marks.append("お金か荷を動かす段を全部閉じた")
    if record["months"] > 1:
        marks.append(f"同じ所で {record['months']} か月続き")
    note = f"（{'、'.join(marks)}）" if marks else ""
    first, *others = record["faults"]
    who = "" if first["island"] is None else f"、{text.island(first['island'])}"
    more = f"（ほかに {len(others)} か所）" if others else ""
    spot = f"段 {first['stage']}{who}、{first['error']}、{first['where']}{more}"
    title = f"ターン {state.turn} を、つまずいた所を外して進めました{note}"
    return Report(
        title=title,
        line=f"{title}。{'。'.join(left_out)}。つまずき: {spot}。計算 {record['tries']} 回",
        faults=tuple(_spot(f) for f in faults),
    )


SHOWN = 5  # 1 行に並べる国や命令の数。多ければ、ほかの数だけを書く


@dataclass(frozen=True)
class _Text:
    """知らせに書く、段・国・命令の名前。"""

    defs: Defs
    state: WorldState

    def join(self, show: Callable[[Any], str], items: list[Any]) -> str:
        rest = len(items) - SHOWN
        more = f"・ほか {rest}" if rest > 0 else ""
        return "・".join(show(x) for x in items[:SHOWN]) + more

    def stage(self, name: str) -> str:
        return self.defs.name("messages", f"stage_{name}")

    def island(self, island_id: int) -> str:
        return f"{self.state.islands[island_id].name}（{island_id}）"

    def order(self, key: tuple[int, int]) -> str:
        island_id, number = key
        orders = self.state.islands[island_id].orders
        kind = next((o.kind for o in orders if o.id == number), None)
        name = "?" if kind is None else self.defs.name("orders", kind)
        return f"{self.island(island_id)}の「{name}」"
