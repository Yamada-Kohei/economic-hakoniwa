"""在庫（国の倉庫と施設の在庫）の出し入れ。量はすべて 1000 分の 1 単位の整数です。

在庫の財は「作られたターン」ごとの組で持ち、古いものから使います。
持ち越せる期間（goods.yaml の shelf_life）を過ぎた組は、傷んで捨てられます。
国の倉庫（フェーズ1の島の共同倉庫）も施設の在庫も、同じ形（hakoniwa_core.state.Stock）です。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hakoniwa_core.state import Stock

Warehouse = Stock  # フェーズ1からの呼び名

# 持ち越せる期間が無期限の財は、作られたターンを区別せずこの番号の組1つにまとめる
_NO_EXPIRY = 0

# その月に施設が作って在庫に入れた量の控え（island.scratch の鍵。{(施設の番号, 財): 量}。MK-71）
MADE_NOW = "made_now"


def total(stock: Stock, good: str) -> int:
    return sum(qty for _, qty in stock.get(good, ()))


def totals(stock: Stock) -> dict[str, int]:
    return {good: total(stock, good) for good in sorted(stock) if total(stock, good)}


def add(
    stock: Stock,
    good: str,
    qty: int,
    turn: int,
    goods_defs: Mapping[str, Mapping[str, Any]],
) -> None:
    if qty <= 0:
        return
    made = turn if "shelf_life" in goods_defs[good] else _NO_EXPIRY
    _put(stock, good, made, qty)


def _put(stock: Stock, good: str, made: int, qty: int) -> None:
    batches = stock.setdefault(good, [])
    for batch in batches:
        if batch[0] == made:
            batch[1] += qty
            return
    batches.append([made, qty])
    batches.sort(key=lambda b: b[0])


def take(stock: Stock, good: str, qty: int) -> int:
    """古い組から qty だけ取り出す。足りなければあるだけ。取り出した量を返す。"""
    return sum(q for _, q in take_batches(stock, good, qty))


def take_batches(
    stock: Stock, good: str, qty: int, last_until: int | None = None
) -> list[list[int]]:
    """古い組から qty だけ取り出し、取り出した組（[作られたターン, 量]）を返す。

    市場で売り手から買い手へ移すときのように、作られたターンを保ったまま移すのに使う。
    last_until を渡すと、作られたターンがそれ以前の組（このターンの終わりに捨てられる組）は、
    ほかの組が尽きてから取り出す。
    """
    batches = stock.get(good)
    if not batches or qty <= 0:
        return []
    if last_until is not None:  # 捨てられる組を後ろに回す（ほかは古い順のまま）
        batches.sort(key=lambda b: (b[0] <= last_until, b[0]))
    taken: list[list[int]] = []
    left = qty
    while batches and left > 0:
        use = min(batches[0][1], left)
        taken.append([batches[0][0], use])
        batches[0][1] -= use
        left -= use
        if batches[0][1] == 0:
            batches.pop(0)
    batches.sort(key=lambda b: b[0])
    if not batches:
        del stock[good]
    return taken


def put_batches(stock: Stock, good: str, batches: list[list[int]]) -> None:
    """take_batches で取り出した組を入れる。"""
    for made, qty in batches:
        if qty > 0:
            _put(stock, good, made, qty)


def expiring(
    stock: Stock, good: str, turn: int, goods_defs: Mapping[str, Mapping[str, Any]]
) -> int:
    """ターン turn の終わりに捨てられる量（持ち越せる期間が残り1ターンの組）。"""
    life = goods_defs.get(good, {}).get("shelf_life")
    if life is None:
        return 0
    return sum(qty for made, qty in stock.get(good, ()) if turn - made >= life)


def doomed(
    stock: Stock, good: str, turn: int, goods_defs: Mapping[str, Mapping[str, Any]], pace: int
) -> int:
    """ターン turn の売りから先、1ターンに pace ずつ古い順に売れるとしたとき、売れきらずに持ち越せる
    期間を過ぎてしまう量（見切り売りの量。W-285）。このターンの終わりに捨てられる組（expiring）は
    数えない（指値なしで出すので）が、このターンの売れる分は先に使う。持ち越せる期間のない財は 0。

    shelf_life が L の組（作られたターン m）は、ターン m + L の売りまで出せる（spoil と同じ）。"""
    life = goods_defs.get(good, {}).get("shelf_life")
    if life is None:
        return 0
    pace = max(0, pace)
    used = out = 0
    for made, qty in sorted(stock.get(good, ())):
        last = made + life
        if last < turn:
            continue
        take = min(qty, max(0, pace * (last - turn + 1) - used))
        used += take
        if last > turn:
            out += qty - take
    return out


def target_turns(turns: float, goods_defs: Mapping[str, Mapping[str, Any]], good: str) -> float:
    """在庫の目安（売れ行きの何ターン分か）: turns（market.inventory_turns）。持ち越せる期間の短い
    物は、その半分（(期間 − 1) ÷ 2 ターン）まで、持ち越せない物（期間 0）は 0（売れ残りを捨て
    ない）。
    施設の操業目標（modules/market の inventory_turns）と商社の持つ量（trade/traders.py）で同じ。"""
    life = goods_defs.get(good, {}).get("shelf_life")
    return turns if life is None else max(0.0, min(turns, (life - 1) / 2))


def spoil(stock: Stock, turn: int, goods_defs: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    """このターンの終わりに、持ち越せる期間を過ぎた組を捨てる。捨てた量を財ごとに返す。

    shelf_life が L の財は、作られたターン t の後 L 回まで次のターンに持ち越せ、
    ターン t + L の終わりに捨てられる（L = 0 は作ったターンのうちに使い切る）。
    """
    spoiled: dict[str, int] = {}
    for good in sorted(stock):
        life = goods_defs.get(good, {}).get("shelf_life")
        if life is None:
            continue
        keep = []
        for made, qty in stock[good]:
            if turn - made >= life:
                spoiled[good] = spoiled.get(good, 0) + qty
            else:
                keep.append([made, qty])
        if keep:
            stock[good] = keep
        else:
            del stock[good]
    return spoiled


def move_all(source: Stock, target: Stock) -> dict[str, int]:
    """source の在庫をすべて target に移す（作られたターンは保つ）。移した量を財ごとに返す。"""
    moved: dict[str, int] = {}
    for good in sorted(source):
        batches = source[good]
        moved[good] = sum(q for _, q in batches)
        put_batches(target, good, batches)
    source.clear()
    return moved


def move_to_warehouse(
    stock: Stock,
    warehouse: Stock,
    turn: int,
    goods_defs: Mapping[str, Mapping[str, Any]],
) -> dict[str, int]:
    """施設の在庫をすべて倉庫に戻す（取り壊しや工事の余りのとき）。"""
    return move_all(stock, warehouse)
