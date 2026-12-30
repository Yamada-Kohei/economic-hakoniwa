"""1 つずつ数える財（自動車・自動車部品。輸送船はまだ）を 1 単位ずつ売り買いする（MK-52）。

goods.yaml の `lot`（見せる単位で 1 単位）を書いた財は、市場・圏の市場・契約で動く量を見せる単位の
1 単位（輸送船 1 隻・自動車 1 台・部品 1 組）の倍にそろえ、施設が作る量は作りかけ（仕掛品）として
施設に持ち越し、1 単位仕上がったところで在庫に入れる。前は 0.041 隻の輸送船や 238.019 台の
自動車が売り買いされていた（2026-12-08 本人「小数点以下で売られるって意味わかんなくない」）。

切り替えは game.yaml の market.whole_units（既定は入）。切なら何もしない（前の形）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple

from hakoniwa_core.allocation import proportional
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


class Parcel(NamedTuple):
    """圏の市場の荷の 1 口（計算の量）。"""

    least: int = 1  # 最低の量。これに満たない荷は出さない
    lot: int = 1  # 量の刻み（1 つずつ数える財の lot。ほかの財は 1）

    def fit(self, qty: int) -> int:
        """qty のうち 1 口に出せる量: 刻みの倍に切り捨て、最低の量に満たなければ 0。"""
        qty = floor(qty, self.lot)
        return qty if qty >= self.least else 0


ANY = Parcel()  # どんな小さな荷も出せる


def shipment(config: Any, goods_defs: Mapping[str, Mapping[str, Any]], good: str) -> Parcel:
    """圏の市場の荷の 1 口（MK-53）。最低の量は game.yaml の trade.min_shipment（見せる単位。既定
    0＝切）で、1 口は最低でも見せる単位の 1 単位になる。前は割合で分けた端で、木材 0.025 m³・石油
    燃料 0.025 t のような荷が届いていた（2026-12-08 本人「すごく少ない単位で貿易が行われている」→
    「最低の量を決めて端数は次へ」）。最低の量を超えた荷の量はそのまま（10.5 トンは 10.5 トンで
    運ぶ。倍にそろえるのは、1 つずつ数える財の lot だけ）。船に積まない財（重さ 0。自分で航海して
    届く輸送船）には最低の量を置かない。切なら lot だけ（前の形）。"""
    lot = lot_of(config, goods_defs, good)
    least = float((config.get("trade") or {}).get("min_shipment", 0) or 0)
    g = goods_defs.get(good) or {}
    if least <= 0 or not g.get("freight_weight"):
        return Parcel(lot, lot)
    unit = max(1, round(least * QUANTITY_SCALE / g.get("display_scale", 1)))
    return Parcel(max(lot, -(-unit // lot) * lot), lot)


def parcel(config: Any, goods_defs: Mapping[str, Mapping[str, Any]], good: str) -> Parcel:
    """商社が圏の市場に出せない端の境目（MK-53）: trade.min_shipment が入なら荷の 1 口（shipment）、
    切なら ANY（端は出ない。前の形）。

    商社は、1 口に満たない端を「売り切った後の残り」とみて、次の荷に足す。端を売れ残りと読むと、
    売り切ったターンに多めに狙う決まり（traders._probing）が働かず、狙う量が切り捨てた量へ寄り
    続けて、圏を通る荷が減っていった（mk5253-1208 で着いた量が 0.87 倍）。"""
    if float((config.get("trade") or {}).get("min_shipment", 0) or 0) <= 0:
        return ANY
    return shipment(config, goods_defs, good)


Share = Callable[[int, Sequence[tuple[int, int, int]]], dict[int, int]]


def in_turns(rule: Share, least: int, turn: int) -> Share:
    """割当ルール rule（market/auction.py の Allocate）の取り分が 1 口 least に満たない相手に、毎
    ターン端を配る代わりに、順番に 1 口ずつ配る（MK-53）。配る量は 0 か、least から注文の量まで。

    小さな相手の取り分と、いちばん多い相手の取り分を合わせ、1 口（least か、それより少し多い量）
    ずつに切り分け直して、取り分に比例した順番で渡す。ほかの相手の取り分は変えない。長い目で見た
    取り分は rule とほぼ同じになる。端をただ捨てると、品不足が続く間、小さな買い手（売りが余る間は
    小さな売り手）は 1 つも買えない。順番はターンから決まる（黄金比の刻みで、受け取るターンが
    固まらないように散らす）。

    同じ優先順位の注文だけが並ぶ市場で使う（圏の市場の注文は、どれも同じ優先順位）。優先順位は
    rule に渡すだけで、切り分ける時には見ないので、違う順位が混ざると、上の順位の分が下の順位へ
    回ることがある。切り分けた量が注文の残りに入りきらない分は配り残す（まれ。売りと買いは少ない
    方に合わせて組むので、お金と在庫は合う）。"""
    if least <= 1:
        return rule

    def run(amount: int, side: Sequence[tuple[int, int, int]]) -> dict[int, int]:
        orders = [row for row in side if row[1] >= least]
        got = {**dict.fromkeys((i for i, _, _ in side), 0), **rule(amount, orders)}
        if all(got[i] >= least for i, _, _ in orders):
            return got
        rich = max(got, key=got.__getitem__)
        pool = [i for i, _, _ in orders if got[i] < least or i == rich]
        total = sum(got[i] for i in pool)
        if total < least:  # みんなを合わせても 1 口に足りない
            return dict.fromkeys(got, 0)
        parts = total // least  # 切り分ける口の数
        # 順番の重みは、rule の丸めで取り分が 0 になった相手にも回るよう、細かい刻みで取り直す
        fine = rule(amount * least, [(i, qty * least, rank) for i, qty, rank in orders])
        whole = max(1, sum(fine[i] for i in pool))
        line = turn * 618_034 % 1_000_000 * whole // 1_000_000
        done = 0
        for i in pool:
            hits, line = divmod(line + fine[i] * parts, whole)
            got[i] = total * (done + hits) // parts - total * done // parts
            done += hits
        # 切り分けた量が注文を超えた分は、荷の渡る相手の、注文の残りに回す
        room = {i: qty - got[i] for i, qty, _ in orders if got[i] > 0}
        over = -sum(min(0, left) for left in room.values())
        more = proportional(over, [(i, left) for i, left in room.items() if left > 0])
        return {i: qty + min(0, room.get(i, 0)) + more.get(i, 0) for i, qty in got.items()}

    return run


def floor(qty: int, lot: int) -> int:
    """qty を lot の倍に切り捨てる。"""
    if lot <= 1:
        return qty
    return max(0, qty) // lot * lot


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
