"""線路の場面: 島ごとに、重さ × 道のりの大きい荷の流れから順に、決めたマス数までつないで線路を敷く。

lf2-rail の測りだけで使う部品。世界と島の番号だけで決まり、乱数は使わない。標準の計画も役所の自動の事業も
線路を引かないので（設計書 18）、貨物駅の測りには線路を敷いた場面が要る。
"""

from __future__ import annotations

import heapq
from collections import defaultdict
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import infra
from hakoniwa_core.economy import freight
from hakoniwa_core.trade import unit_tons

LENGTHS = (16, 32, 64)  # 線路のマス数。島の番号の順にくり返す（公開世界の線路は 4〜112 マス）


def length_of(island: Any) -> int:
    return LENGTHS[island.id % len(LENGTHS)]


def flows(island: Any, defs: Any, config: Any) -> tuple[list[tuple], Any]:
    """(出るマス, 着くマス, 重さ × 道のり) の並びと、島の道のり。売り手から近い買い手の順に、今の人手の割合で動いた量を
    割り当て、余りは家へ運ぶ（町ごとに一番近い売り手から）。"""
    calc = freight._Rates(island, defs, config)
    routes, positions = calc.routes, freight.positions

    def moved(f: Any, qty: int) -> float:
        if "freight_goods" in f.economy or not f.built:
            return qty / 1000
        return qty / 1000 * min(1.0, f.workers / max(1, fac.workers_of(defs, f)))

    homes = [((t.x, t.y), t.population) for t in island.tiles if t.population > 0]
    people = sum(p for _, p in homes) or 1
    out, rest, sellers = [], defaultdict(float), defaultdict(list)
    for f in island.facilities:
        for good, qty, sell in calc.trade.goods.get(f.id) or []:
            left, tons = moved(f, qty), unit_tons(defs, good)
            if not sell or left <= 0 or tons <= 0:
                continue
            here, found = positions(f), []
            for other, want in calc.trade.buyers.get(good, []):
                d = routes.reach(here, positions(other)) if other.id != f.id else None
                if d is not None:
                    found.append((d, moved(other, want), positions(other)[0]))
            for d, want, goal in sorted(found, key=lambda r: r[0]):
                got = min(left, want)
                if got > 0:
                    out.append((here[0], goal, got * tons * d))
                    left -= got
                if left <= 0:
                    break
            if left > 0 and good in calc.trade.household:
                rest[good] += left * tons
                sellers[good].append(here)
    for good, tons in rest.items():
        for home, persons in homes:
            near = [(d, h[0]) for h in sellers[good] if (d := routes.reach(h, [home])) is not None]
            if near:
                d, start = min(near)
                out.append((start, home, tons * persons / people * d))
    return out, routes


def network(island: Any, defs: Any, config: Any, limit: int) -> set[tuple[int, int]]:
    """重さ × 道のりの大きい流れから順につないだ、limit マスまでの 1 つにつながった線路のマス。"""
    found, routes = flows(island, defs, config)
    size, weights = island.size, routes._weights
    tiles: set[tuple[int, int]] = set()
    root = None

    def shortest(a: tuple[int, int], b: tuple[int, int]) -> list[tuple[int, int]]:
        dist, prev, heap = {a: 0.0}, {}, [(0.0, a)]
        while heap:
            d, p = heapq.heappop(heap)
            if p == b:
                break
            if d > dist[p]:
                continue
            for q in ((p[0] - 1, p[1]), (p[0] + 1, p[1]), (p[0], p[1] - 1), (p[0], p[1] + 1)):
                if 0 <= q[0] < size and 0 <= q[1] < size and weights[q[1] * size + q[0]]:
                    step = d + (0.01 if q in tiles else 1)  # もう敷いた線路を通るほうを選ぶ
                    if q not in dist or step < dist[q]:
                        dist[q], prev[q] = step, p
                        heapq.heappush(heap, (step, q))
        if b not in dist:
            return []
        path = [b]
        while path[-1] != a:
            path.append(prev[path[-1]])
        return path

    for a, b, _ in sorted(found, key=lambda r: (-r[2], r[0], r[1])):
        path = shortest(a, b) if a != b else []
        if root is not None and path and not set(path) & tiles:
            path += shortest(a, root)
        new = set(path) - tiles
        if not new or len(tiles) + len(new) > limit:
            continue
        tiles |= new
        root = root or a
        if len(tiles) >= limit:
            break
    return tiles


def lay(island: Any, defs: Any, config: Any) -> int:
    """島に線路を敷く（整備度も維持の目標も 100%）。敷いたマス数を返す。"""
    if not island.has_economy:
        return 0
    tiles = network(island, defs, config, length_of(island))
    for x, y in tiles:
        infra.set_level(island.tile(x, y), "rail", infra.FULL, infra.FULL)
    freight.forget(island)
    return len(tiles)
