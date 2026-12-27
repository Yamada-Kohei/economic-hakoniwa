"""1 つずつ数える財（自動車・自動車部品。輸送船はまだ）を 1 単位ずつ売り買いする（MK-52）。

goods.yaml の `lot`（見せる単位で 1 単位）を書いた財は、市場・圏の市場・契約で動く量を見せる単位の
1 単位（輸送船 1 隻・自動車 1 台・部品 1 組）の倍にそろえ、施設が作る量は作りかけ（仕掛品）として
施設に持ち越し、1 単位仕上がったところで在庫に入れる。前は 0.041 隻の輸送船や 238.019 台の
自動車が売り買いされていた（2026-12-08 本人「小数点以下で売られるって意味わかんなくない」）。

切り替えは game.yaml の market.whole_units（既定は入）。切なら何もしない（前の形）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hakoniwa_core.units import QUANTITY_SCALE

WIP = "wip"  # 施設の作りかけ（Facility.economy["wip"][財] = 1000 分の 1 単位）
CARRY = "lot_carry"  # 1 単位に満たない買いの持ち越し（island.economy.ext["lot_carry"][財][買い手]）


def enabled(config: Any) -> bool:
    return bool(config.get("market").get("whole_units", False))


def size(goods_defs: Mapping[str, Mapping[str, Any]], good: str) -> int:
    """財 good の 1 単位（計算の量。1000 分の 1 単位）。lot を書かない財は 1（そろえない）。"""
    g = goods_defs.get(good) or {}
    lot = g.get("lot")
    if not lot:
        return 1
    return max(1, round(lot * QUANTITY_SCALE / g.get("display_scale", 1)))


def lot_of(config: Any, goods_defs: Mapping[str, Mapping[str, Any]], good: str) -> int:
    """切り替えが入なら size、切なら 1。"""
    return size(goods_defs, good) if enabled(config) else 1


def shipment(config: Any, goods_defs: Mapping[str, Mapping[str, Any]], good: str) -> int:
    """圏の市場の荷の 1 口の刻み（計算の量。MK-53）: game.yaml の trade.min_shipment（見せる単位。
    既定 0＝切）と 1 つずつ数える財の lot の大きい方（lot の倍）。圏の市場の板寄せと船ごとの荷は
    この倍にそろえるので、1 口は最低でも見せる単位の 1 単位になる。前は割合で分けた端で、木材
    0.025 m³・石油燃料 0.025 t のような荷が届いていた（2026-12-08 本人「すごく少ない単位で貿易が
    行われている」→「最低の量を決めて端数は次へ」）。端の扱いは parcel に書いた。0 なら lot だけ
    （前の形）。"""
    lot = lot_of(config, goods_defs, good)
    least = float((config.get("trade") or {}).get("min_shipment", 0) or 0)
    if least <= 0:
        return lot
    g = goods_defs.get(good) or {}
    unit = max(1, round(least * QUANTITY_SCALE / g.get("display_scale", 1)))
    return max(lot, -(-unit // lot) * lot)


def parcel(config: Any, goods_defs: Mapping[str, Mapping[str, Any]], good: str) -> int:
    """商社が圏の市場に出せない端の境目（計算の量。MK-53）: trade.min_shipment が入なら荷の刻み
    （shipment）、切なら 1（端は出ない。前の形）。

    商社は、これに満たない端を「売り切った後の残り」とみて、次の荷に足す。端を売れ残りと読むと、
    売り切ったターンに多めに狙う決まり（traders._probing）が働かず、狙う量が切り捨てた量へ寄り
    続けて、圏を通る荷が減っていった（mk5253-1208 で着いた量が 0.87 倍）。"""
    if float((config.get("trade") or {}).get("min_shipment", 0) or 0) <= 0:
        return 1
    return shipment(config, goods_defs, good)


def floor(qty: int, lot: int) -> int:
    """qty を lot の倍に切り捨てる。"""
    if lot <= 1:
        return qty
    return max(0, qty) // lot * lot


def split(parts: list[tuple[Any, int]], lot: int) -> list[tuple[Any, int]]:
    """運ぶ船ごとの量 parts を、それぞれ lot の倍に切り捨てる（どの船にも 1 単位に満たない端を
    載せない。運べなかった端は買わない）。"""
    if lot <= 1:
        return parts
    return [(c, floor(q, lot)) for c, q in parts]


# --- 施設の作りかけ ---------------------------------------------------------------


def wip(f: Any, good: str) -> int:
    return int(f.economy.get(WIP, {}).get(good, 0))


def finish(f: Any, good: str, amount: int, lot: int) -> int:
    """施設 f がこのターンに作った amount を作りかけに足し、仕上がった 1 単位の倍を取り出して
    返す（在庫に入れる量）。残りは作りかけとして持ち越す。"""
    if lot <= 1:
        return amount
    table = f.economy.setdefault(WIP, {})
    total = table.get(good, 0) + amount
    done = floor(total, lot)
    left = total - done
    if left > 0:
        table[good] = left
    else:
        table.pop(good, None)
    if not table:
        f.economy.pop(WIP, None)
    return done


# --- 1 単位に満たない買いの持ち越し ------------------------------------------------


def carry_table(island: Any, good: str) -> dict[str, int]:
    return island.economy.ext.setdefault(CARRY, {}).setdefault(good, {})


def whole_order(carried: int, qty: int, lot: int) -> tuple[int, int]:
    """前のターンからの持ち越し carried と今の買いたい量 qty から、出す注文の量（lot の倍）と
    次へ持ち越す量（lot 未満）を返す。毎ターン 0.1 隻ずつ買いたい買い手は、10 ターンに 1 隻買う。"""
    total = max(0, carried) + max(0, qty)
    whole = floor(total, lot)
    return whole, min(lot - 1, total - whole)
