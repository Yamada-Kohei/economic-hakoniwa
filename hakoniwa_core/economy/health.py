"""病院と、医療の届き方（PO-76。2027-01-01、W-510。game.yaml の population.health）。

国が建てる病院（facilities.yaml の hospital）は、年の予算の医療費（HEALTH）で職員の賃金と薬を払い、
届く範囲に住む人を受け持ちます。マスごとの医療の届いた割合は、現実の医療の届き具合の測り方
（2 段階の受け持ち範囲の方法。2SFCA）と同じに数えます。

1. 病院ごとに、受け持てる人数（health の capacity × 規模 × 稼働率）を、radius マスまでに住む人の
   数で割る。
2. マスごとに、届く病院の分を足す（1 を超えた分は使わない）。

遠い町には届かず、人の多い所では 1 つの病院を分け合い、近くにもう 1 つ建てれば足し合わさります。
亡くなる割合を下げるのは人口の段（modules/population）で、ここは数えるだけです（状態を変えない）。
"""

from __future__ import annotations

from collections.abc import Iterable

from hakoniwa_core import facilities as fac
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import HEALTH, is_stopped, public_cost
from hakoniwa_core.geo import distance, within
from hakoniwa_core.state import Facility, IslandState

__all__ = [
    "HEALTH",
    "best_sites",
    "enabled",
    "newly_reached",
    "patients",
    "planned",
    "reach",
    "residents",
    "seats",
    "share",
]

Pos = tuple[int, int]
SWITCH = "population.health.enabled"


def enabled(config: GameConfig) -> bool:
    return bool(config.get(SWITCH))


def residents(island: IslandState) -> dict[Pos, int]:
    """人の住むマスと、住む人の数。"""
    return {(t.x, t.y): t.population for t in island.tiles if t.population > 0}


def seats(defs: Defs, f: Facility, full: bool = False) -> float:
    """病院 f が受け持てる人数（病院でなければ 0。占領されたマスの病院も 0）。

    full が真なら、工事中も含めて全力で動いたとみる。"""
    spec = defs.facilities[f.kind].get("health")
    if not spec or not (full or f.built) or f.ext.get("occupied"):
        return 0.0
    rate = fac.FULL if full else max(0, f.operating_rate)
    return spec["capacity"] * fac.size_of(f) * rate / fac.FULL


def planned(island: IslandState, defs: Defs, config: GameConfig) -> dict[str, int]:
    """国庫の取り置きの見積もりの下限: 建っている病院を全力で動かす 1 か月分（賃金と薬）。

    前のターンの支出だけで見積もると、病院が開いた月は取り置きが無く、国庫の苦しい国では、後ろの
    公共事業が先に全部を取り置いて、いつまでも開けない（兵の賃金の military.planned と同じ）。"""
    running = [
        f
        for f in island.facilities
        if defs.facilities[f.kind].get("health")
        and f.built
        and not f.ext.get("occupied")
        and not fac.is_paused(f)
        and not is_stopped(f)
    ]
    if not running:
        return {}
    return {HEALTH: sum(public_cost.month(island, defs, config, f) for f in running)}


def patients(island: IslandState, defs: Defs, kind: str, pos: Pos) -> dict[Pos, int]:
    """病院 kind が pos にあるとき、届く範囲に住む人（マスごと）。"""
    people = residents(island)
    radius = defs.facilities[kind]["health"]["radius"]
    return {p: people[p] for p in within(island, pos, radius) if p in people}


def reach(island: IslandState, defs: Defs, full: bool = False) -> dict[Pos, float]:
    """マスごとの、医療の届いた割合（0〜1。届かないマスは入れない）。

    full が真なら、工事中も含めて、どの病院も全力で動いたときの見込み（建てる所を選ぶとき）。"""
    out: dict[Pos, float] = {}
    for f in island.facilities:
        held = seats(defs, f, full)
        if held <= 0:
            continue
        near = patients(island, defs, f.kind, fac.position(f))
        total = sum(near.values())
        for p in near:
            out[p] = out.get(p, 0.0) + held / total
    return {p: min(1.0, v) for p, v in out.items()}


def share(island: IslandState, reached: dict[Pos, float]) -> float:
    """住民のうち、医療の届いた人の割合（0〜1）。"""
    people = residents(island)
    total = sum(people.values())
    return sum(n * reached.get(p, 0.0) for p, n in people.items()) / total if total else 0.0


def newly_reached(
    island: IslandState, defs: Defs, kind: str, sites: Iterable[Pos]
) -> dict[Pos, int]:
    """sites のマスに病院 kind を 1 つ足す（建て増しも）と、新しく医療の届く人の見込み（マスごと）。

    今ある病院と工事中の病院は、全力で動いたとみて引く。"""
    spec = defs.facilities[kind]["health"]
    people = residents(island)
    now = reach(island, defs, full=True)
    out = {}
    for pos in sites:
        near = [p for p in within(island, pos, spec["radius"]) if p in people]
        total = sum(people[p] for p in near)
        more = spec["capacity"] / total if total else 0.0
        out[pos] = round(
            sum(people[p] * (min(1.0, now.get(p, 0.0) + more) - now.get(p, 0.0)) for p in near)
        )
    return out


def best_sites(island: IslandState, defs: Defs, kind: str, count: int) -> list[tuple[Pos, int]]:
    """病院 kind を建てる（建て増す）と新しく医療の届く人が多いマスと、その人数（多い順に count か所
    まで）。

    新しく建てるマスと、今ある病院の建て増しを、同じ並びで比べる（空き地を先にすると、人のいない
    遠くに空き地が残っているだけで、町の病院の建て増しを見落とす）。同じ人数なら、新しく建てるほう、
    首都に近いほうの順。隣り合うマスばかりにならないよう、2 か所目からは、先に選んだマスから
    radius マスより離れた所だけ。"""
    bigger = {}  # マス → 建て増しか。並びは首都に近い順
    for pos in within(island, island.capital or (0, 0), island.size):
        if (
            island.tile(*pos).zone == fac.ZONE_NONE
            and fac.placement_problem(defs, island, kind, *pos, expand=True) is None
        ):
            bigger[pos] = fac.expansion_target(island, kind, *pos) is not None
    radius = defs.facilities[kind]["health"]["radius"]
    chosen: list[tuple[Pos, int]] = []
    gains = newly_reached(island, defs, kind, bigger)
    for pos, people in sorted(gains.items(), key=lambda item: (-item[1], bigger[item[0]])):
        if people <= 0 or len(chosen) == count:
            break
        if all(distance(pos, other) > radius for other, _ in chosen):
            chosen.append((pos, people))
    return chosen
