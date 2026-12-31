"""火力発電所の燃料の取得原価と、このターンの受け取り・使用量（FM-63・FM-64）。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, NamedTuple

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.state import Facility, IslandState, MarketRecord
from hakoniwa_core.units import money_of, round_money, unit_price

BOOK = "fuel_book"  # f.economy: 財 → {quantity（1000分の1単位）, value（運賃を除く取得原価）}
FLOW = "fuel_flow"  # f.economy: turn, acquired・used（財ごとの量）, value（原価の増減）
FUELS = frozenset(("coal", "fuel"))
RESERVES = "fuel_reserves"  # island.scratch: 財 → Reserves（reserve_in_demand が切なら書かない）


class Reserves(NamedTuple):
    """このターンの、発電所の燃料の備えの買い（FM-97）。市場の記録の買いたい量と買えなかった量には
    入れていない分（売れた量には、備えに買えた分がもう入っている）。"""

    ordered: int = 0  # 注文した量
    short: int = 0  # うち、今の値段で買えなかった量
    burned: int = 0  # うち、使った分の補充（備えを増やす分を除く）


def fuel_goods(defs: Defs, f: Facility, all_recipes: bool = False) -> set[str]:
    """発電所の作り方で使う燃料。作り方を戻すまで持っておく燃料も取得原価を残す。"""
    definition = defs.facilities[f.kind]
    if definition.get("category") != "power":
        return set()
    recipes = definition["recipes"].values() if all_recipes else (fac.recipe_of(defs, f),)
    return {g for recipe in recipes for g, q in recipe["inputs"].items() if q > 0 and g in FUELS}


def reserve_in_demand(config: GameConfig) -> bool:
    """発電所の燃料の備えの買いを、商社の狙う量と新しい工場の見込みが見る買いたい量に入れる切り替え
    （FM-97）。古い設定では切。"""
    return bool(config.get("power").get("fuel_reserve_in_demand", False))


def reserve_in_plan(config: GameConfig) -> bool:
    """計画経済の島でも、発電所の燃料の備えの買いを、国営の商社の狙う量・持つ量と、輸入を始める合図に
    入れる切り替え（FM-105。FM-97 の reserve_in_demand が入のときだけ効く）。古い設定では切。"""
    return bool(config.get("power").get("fuel_reserve_in_plan", False))


def _reserves(island: IslandState, good: str) -> Reserves:
    return island.scratch.get(RESERVES, {}).get(good, Reserves())


def wanted(island: IslandState, record: MarketRecord) -> int:
    """運ぶ側（商社の狙う量）が見る、島の買いたい量（FM-97）: 市場の記録の買いたい量に、発電所の
    燃料の備えの買いの注文を足す（備えを積み増す分も、商社が運んでこないと積めない）。"""
    return record.demand + _reserves(island, record.good).ordered


def burned(island: IslandState, record: MarketRecord) -> int:
    """掘る側（新しい工場の見込み）が見る、島の買いたい量（FM-97）: 市場の記録の買いたい量に、
    備えの買いのうち使った分の補充を足す（備えを積み増す分は一度きりなので、何年も使う施設を
    建てる見込みには入れない）。"""
    return record.demand + _reserves(island, record.good).burned


def reserve_short(island: IslandState, good: str) -> int:
    """燃料の備えの買いのうち、今の値段で買えなかった量（FM-97）。"""
    return _reserves(island, good).short


def is_thermal(defs: Defs, f: Facility) -> bool:
    return bool(fuel_goods(defs, f, all_recipes=True))


def _per_power(defs: Defs, good: str, power: str) -> float:
    """電力 1 を作るのに火力発電所が燃やす燃料 good の量（作り方が何通りもあれば一番少ない物）。"""
    recipes = [
        recipe
        for definition in defs.facilities.values()
        if definition.get("category") == "power"
        for recipe in definition["recipes"].values()
        if recipe["inputs"].get(good, 0) > 0 and recipe["outputs"].get(power, 0) > 0
    ]
    return min((r["inputs"][good] / r["outputs"][power] for r in recipes), default=0.0)


def own_share(config: GameConfig, recipe: Mapping[str, Any], power: str) -> float:
    """自家発電（FM-106）で動ける割合。切り替えが切・燃料を作らない・電気の要らない作り方は 0。"""
    spec = config.get("power").get("own_fuel") or {}
    burns = any(recipe["outputs"].get(good, 0) > 0 for good in FUELS)
    return spec["share"] if spec.get("enabled") and burns and recipe["inputs"].get(power) else 0.0


def own_power(
    defs: Defs, config: GameConfig, recipe: Mapping[str, Any], rate: int, served: int, power: str
) -> tuple[int, dict[str, int]]:
    """自家発電（FM-106。power.own_fuel）: 燃料（石炭・石油燃料）を作る施設は、送電網の電気が
    足りない時、作った燃料の一部を燃やして、全力の share まで動く。(稼働率, 燃やす燃料) を返す。
    rate は電気のほかの理由で決まる稼働率、served は送電網の電気で動ける稼働率（1000 分の 1）。"""
    own = min(rate, round_money(fac.FULL * own_share(config, recipe, power)))
    if own <= served:
        return served, {}
    good = next(g for g in sorted(FUELS) if recipe["outputs"].get(g, 0) > 0)
    fuel = _per_power(defs, good, power)
    if fuel <= 0:
        return served, {}
    need = recipe["inputs"][power]
    missing = fac.scale(need, own) - fac.scale(need, served)
    efficiency = config.get("power.own_fuel.efficiency")
    return own, {good: math.ceil(missing * fuel / efficiency)}


def ensure_book(defs: Defs, f: Facility, prices: Mapping[str, int]) -> dict[str, dict[str, int]]:
    """帳簿のないセーブは、移し替えの時点の在庫と値段で始める。"""
    fuels = fuel_goods(defs, f, all_recipes=True)
    if not fuels:
        return {}
    book = f.economy.setdefault(BOOK, {})
    for good in sorted(fuels):
        if good not in book:
            quantity = stock.total(f.stock, good)
            book[good] = {"quantity": quantity, "value": money_of(prices.get(good, 0), quantity)}
    return book


def reset_book(defs: Defs, f: Facility, prices: Mapping[str, int]) -> None:
    """所有権が移るときは、引き継ぐ在庫の現価で取得原価を置き直す。"""
    if not is_thermal(defs, f):
        return
    f.economy.pop(BOOK, None)
    ensure_book(defs, f, prices)


def _flow(f: Facility, turn: int) -> dict[str, Any]:
    flow = f.economy.get(FLOW)
    if flow is None or flow.get("turn") != turn:
        flow = {"turn": turn, "acquired": {}, "used": {}, "value": {}}
        f.economy[FLOW] = flow
    return flow


def _reconcile_good(f: Facility, good: str, price: int, turn: int) -> dict[str, int]:
    """在庫の損失など、通常の受け取り・燃焼以外の増減を原価帳簿に合わせる。"""
    book = f.economy.setdefault(BOOK, {})
    quantity = stock.total(f.stock, good)
    if good not in book:
        book[good] = {"quantity": quantity, "value": money_of(price, quantity)}
    item = book[good]
    change = quantity - item["quantity"]
    if change:
        value = (
            money_of(price, change)
            if change > 0
            else -(item["value"] * -change // item["quantity"])
        )
        item["quantity"] = quantity
        item["value"] += value
        flow = _flow(f, turn)
        flow["value"][good] = flow["value"].get(good, 0) + value
    return item


def reconcile_book(defs: Defs, f: Facility, prices: Mapping[str, int], turn: int) -> None:
    """戦災や徴発で失った燃料は平均原価で減らす。燃焼量・正規の受け取りには数えない。"""
    for good in sorted(fuel_goods(defs, f, all_recipes=True)):
        _reconcile_good(f, good, prices.get(good, 0), turn)


def acquire(defs: Defs, f: Facility, good: str, qty: int, price: int, turn: int) -> None:
    """在庫へ入れる前に、市場の約定価格か倉庫へ払った値段で足す（運賃を含めない）。"""
    if qty <= 0 or good not in fuel_goods(defs, f, all_recipes=True):
        return
    item = _reconcile_good(f, good, price, turn)
    value = money_of(price, qty)
    item["quantity"] += qty
    item["value"] += value
    flow = _flow(f, turn)
    flow["acquired"][good] = flow["acquired"].get(good, 0) + qty
    flow["value"][good] = flow["value"].get(good, 0) + value


def acquired(f: Facility, good: str, turn: int) -> int:
    """このターンに市場と国の倉庫から手に入れた燃料の量（買い足しの2巡目の前に読む）。"""
    flow = f.economy.get(FLOW)
    if flow is None or flow.get("turn") != turn:
        return 0
    return flow["acquired"].get(good, 0)


def consume(defs: Defs, f: Facility, good: str, qty: int, turn: int) -> int:
    """在庫から取り出す前に平均取得原価で減らし、使った額を返す。"""
    if qty <= 0 or good not in fuel_goods(defs, f, all_recipes=True):
        return 0
    item = f.economy[BOOK][good]
    used = min(qty, item["quantity"])
    value = item["value"] * used // item["quantity"] if item["quantity"] else 0
    item["quantity"] -= used
    item["value"] -= value
    flow = _flow(f, turn)
    flow["used"][good] = flow["used"].get(good, 0) + qty
    flow["value"][good] = flow["value"].get(good, 0) - value
    return value


def input_prices(
    defs: Defs,
    config: GameConfig,
    f: Facility,
    prices: Mapping[str, int],
    utilization: int | None = None,
) -> dict[str, int]:
    """次に使う燃料のうち在庫は平均と現価の安い方、足りない割合は現価で見る。"""
    fuels = fuel_goods(defs, f)
    if not fuels:
        return {}
    book = ensure_book(defs, f, prices)
    rate = (
        f.economy.get("input_plan", f.economy.get("target", fac.FULL))
        if utilization is None
        else utilization
    )
    recipe = fac.recipe_of(defs, f)
    out = {}
    for good in sorted(fuels):
        need = fac.scale(recipe["inputs"][good], rate)
        current = prices.get(good, 0)
        item = book[good]
        held = min(need, stock.total(f.stock, good), item["quantity"])
        if need > 0 and held > 0:
            average = unit_price(item["value"], item["quantity"])
            out[good] = (min(average, current) * held + current * (need - held)) // need
        else:
            out[good] = current
    return out


def inventory_value(defs: Defs, f: Facility, prices: Mapping[str, int]) -> int:
    """施設の帳簿の在庫。燃料は平均取得原価、ほかの物は今の値段。"""
    book = ensure_book(defs, f, prices)
    return sum(
        book[g]["value"] if g in book else money_of(prices.get(g, 0), q)
        for g, q in stock.totals(f.stock).items()
    )
