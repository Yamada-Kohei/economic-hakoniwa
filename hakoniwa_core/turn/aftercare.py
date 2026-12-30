"""つまずいたターンの後始末（GT-54・GT-57。設計書 12 確かめ方「つまずいたターンの守り」）。

rerun.py が、つまずいた所を外して通した世界を保存する前に、約束の期日を延ばし、何が休みだったかを
遊ぶ人のログに書き、守りが動いた記録を世界に残す。

ひと月休んだ国の記録（統計・市場の記録・施設の帳簿）は、前の月の分で補う（carry）。前の月の記録を
持っているのはサーバーなので、呼ぶのはサーバーの側（server/turns/relief.py）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from hakoniwa_core.diplomacy import treaties
from hakoniwa_core.state import (
    ORDER_FAILED,
    FacilityBook,
    IslandState,
    LogEntry,
    MarketRecord,
    WorldState,
)
from hakoniwa_core.trade import contracts
from hakoniwa_core.turn.engine import Engine
from hakoniwa_core.turn.relief import REASONS, TRADE, Fault, Relief
from hakoniwa_core.turn.rerun import Outcome

HISTORY = "relief_log"  # world.ext: 守りが動いたターンの記録（古い順）
KEEP = 12  # 残す記録の数

# 前の月から写さない統計の、名前の頭。写すと、同じ事を 2 度数える。
NOT_CARRIED = (
    # 世界の段が、その月の出来事（戦い・株・移民・沈んだ船）や順位として書く物。漏れがないかは
    # tests/core/test_turn_aftercare.py が見る
    "military.killed",
    "military.kills",
    "military.wounded",
    "military.civilian_dead",
    "military.refugees",
    "military.missiles_fired",
    "military.units",
    "military.fleets",
    "military.ships",
    "civil_war.",
    "stocks.",
    "migration.",
    "experience_rank.",
    "titles",
    "trade.ships_sunk",
    "trade.cargo_sunk",
    # 国の中と貿易で、その月に起きた事の数（起きない月は書かない。餓死した人の数は STARVED で見る）
    "aid.",
    "banks.failed",
    "banks.merged",
    "firms.abandoned",
    "firms.bankrupt",
    "firms.closed",
    "firms.demolished",
    "firms.entered",
    "firms.graded",
    "firms.invested",
    "firms.receiver_",
    "firms.resold",
    "firms.restructured",
    "firms.shipping_successor",
    "fx.peg_broken",
    "military.deserted",
    "politics.destroyed",
    "politics.halted",
    "population.evicted",
    "population.fled_to_villages",
    "population.relocated",
    "population.returned_to_towns",
    "population.went_home",
    "receivership.relapsed",
    "receivership.unfunded",
    "trade.ships_exited",
)
STARVED = ".starved"  # 餓死した人の数の統計（国・階層・軍）の、名前の終わり


def settle(engine: Engine, outcome: Outcome) -> dict[str, Any]:
    """通った世界を、保存できる形に整える。世界に残した、守りが動いた記録（HISTORY）を返す。"""
    world, relief = outcome.world, outcome.relief
    closed = [s.name for s in engine.stages if s.name in relief.closed]  # 段の順
    _postpone(world, relief)
    _tell(world, relief, closed)
    record = {
        "turn": world.turn,
        "tries": outcome.tries,
        "faults": _distinct(outcome.faults),
        "order": sorted([i, n] for i, n in relief.order),
        "orders": sorted(relief.orders),
        "no_trade": sorted(relief.no_trade),
        "resting": sorted(relief.resting),
        "handed": [s.name for s in engine.stages if s.name in relief.handed],
        "closed": closed,
    }
    history = [*world.ext.get(HISTORY, ()), record][-KEEP:]
    record["months"] = _months(history)
    world.ext[HISTORY] = history
    return record


# --- 約束の期日 -------------------------------------------------------------------------------


def _postpone(world: WorldState, relief: Relief) -> None:
    """守りのせいで払えなかった、講和の賠償と援助の約束の期日を延ばす。払えなかったのは、払う国が
    ひと月休んだか、払う国の援助の命令を守りで失敗にしたとき。"""
    failed = {
        (i, o.payload.get("partner"), o.payload.get("currency", i))
        for i, island in world.islands.items()
        for o in island.orders
        if o.kind == "send_aid"
        and o.payload.get("good") is None
        and o.status == ORDER_FAILED
        and o.executed_turn == world.turn
        and o.reason in REASONS
    }
    treaties.postpone(
        world,
        world.turn,
        lambda payer, payee, currency: (
            payer in relief.resting or (payer, payee, currency) in failed
        ),
    )


# --- 遊ぶ人への知らせ -------------------------------------------------------------------------


def _tell(world: WorldState, relief: Relief, closed: list[str]) -> None:
    """何が休みだったかを、国のログに書く（失敗にした命令のわけは、断った所が書いている）。"""
    if closed:
        for i in world.island_ids():
            world.islands[i].log.append(LogEntry("relief_stage_closed", {"stages": closed}))
    for i in sorted(relief.resting):
        world.islands[i].log.append(LogEntry("relief_rested", {}))
    if TRADE in relief.closed:
        return  # 貿易は全部の国が休み
    for i in sorted(relief.no_trade - relief.resting):
        world.islands[i].log.append(LogEntry("relief_trade_rested", {}))
    waiting = set()  # (知らせる国, 貿易を休んだ契約の相手)
    for c in contracts.contracts(world):
        sides = {c["buyer"], c["seller"]}
        if contracts.in_term(c, world.turn) and sides <= world.islands.keys():
            here = sides - relief.outside
            waiting |= {(i, partner) for i in here for partner in sides & relief.outside}
    for i, partner in sorted(waiting):
        args = {"country": world.islands[partner].name}
        world.islands[i].log.append(LogEntry("relief_partner_rested", args))


# --- 守りが動いた記録 -------------------------------------------------------------------------


def _distinct(faults: Sequence[Fault]) -> list[dict[str, Any]]:
    """つまずいた所（段・国・例外・行）。計算し直すたびに同じ所で落ちた分は 1 つにする。"""
    rows = {(f.stage, f.island, f.error, f.where): None for f in faults}
    return [dict(zip(("stage", "island", "error", "where"), row, strict=True)) for row in rows]


def _months(history: Sequence[Mapping[str, Any]]) -> int:
    """最後の記録のつまずきが、同じ国の同じ行で、何か月続いているか（一番長い物。残した記録の
    数まで）。"""
    last = history[-1]
    going = {_spot(f) for f in last["faults"]}
    months = 1
    for back, record in enumerate(reversed(history[:-1]), start=1):
        going &= {_spot(f) for f in record["faults"]}
        if not going or record["turn"] != last["turn"] - back:
            break
        months += 1
    return months


def _spot(fault: Mapping[str, Any]) -> tuple[Any, ...]:
    return fault["stage"], fault["island"], fault["where"]


# --- 前の月の記録で補う -----------------------------------------------------------------------


def carried(name: str) -> bool:
    """休んだ月に、前の月から写す統計か。"""
    return not name.startswith(NOT_CARRIED) and not name.endswith(STARVED)


def carry(
    island: IslandState,
    stats: Mapping[str, float],
    markets: Sequence[MarketRecord],
    books: Sequence[FacilityBook],
) -> None:
    """ひと月休んだ国の記録を、前の月の分で補う（順位や一覧から、その国が消えないように）。この月に
    世界の段が書いた統計は、この月の値を残す。"""
    island.stats = {**{k: v for k, v in stats.items() if carried(k)}, **island.stats}
    island.markets = [*markets, *island.markets]
    island.books = [*books, *island.books]
