"""止まっている施設が動き始めるときの作り方（設計書 05 の FM-95、台帳 W-423。切り替え
firms.idle_by_hand）。

機械化した施設（農場・牧場・漁港・林業場）は燃料が切れると手作業で動き（FM-51）、肥料ありの畑は
肥料が切れると肥料なしで動く（FM-53）。どちらも手元の割合を、今の操業目標で使う分に足りるかで
決める（facilities.refresh_fuel・refresh_fertilizer）。操業目標が 0 の施設は 1 つも使わないので
「足りている」になり、値札の下限と採算（prices.unit_floor・variable_profit）に、島で買えない燃料や
肥料の費用が入る。燃料の値段が何十倍にもなった島では、在庫の値札が燃料と一緒に上がって売れず、
手作業なら作れる値段でも止まったままになった。

止まっている施設は、これから動き始めるときに作り方を選べる。機械（肥料あり）と手作業（肥料なし）の
うち、今の値段で 1 単位を安く作れるほうで動き始めるとみる。安いほうを取るので、下限は前より高く
ならない。機械（肥料あり）のほうが安いふだんの値段では、前と何も変わらない。
"""

from __future__ import annotations

from dataclasses import replace
from itertools import product

from hakoniwa_core import facilities as fac
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import freight, prices
from hakoniwa_core.economy.prices import Prices
from hakoniwa_core.state import Facility, IslandState

SWITCH = "idle_by_hand"  # 設定 firms.idle_by_hand


def idle_shares(defs: Defs, f: Facility) -> list[str]:
    """施設 f の、動き始めるときに選べる手元の割合の鍵（燃料 FUEL_SHARE、肥料 FERTILIZER_SHARE）:
    今の作り方が使うのに、操業目標で使う分が 0 の物。動いている施設なら空。"""
    if not f.built:
        return []
    inputs = fac.recipe_of(defs, f, fuelled=False)["inputs"]
    target = f.economy.get("target", fac.FULL)

    def idle(good: str) -> bool:
        return inputs.get(good, 0) > 0 and fac.scale(inputs[good], target) <= 0

    keys = []
    if fac.GRADE in f.ext and idle(fac.FUEL):
        keys.append(fac.FUEL_SHARE)
    if fac.grow_turns(defs, f.kind, f.recipe) > 0 and idle(fac.FERTILIZER):
        keys.append(fac.FERTILIZER_SHARE)
    return keys


def cheaper_shares(
    defs: Defs, config: GameConfig, f: Facility, keys: list[str], market: Prices, rate: int
) -> dict[str, int]:
    """手元の割合の鍵 keys ごとに、足りている（1000）と 1 つもない（0）のうち、施設 f が 1 単位を
    安く作れるほう（売り値の下限 prices.unit_floor の低いほう。同じなら足りている）。market は
    島の値段、rate は施設の運賃の率。"""
    good = next(iter(fac.outputs_of(defs, fac.steady(f))))
    wage = f.economy.get("wage", 0)

    def cost(shares: tuple[int, ...]) -> int:
        seen = replace(f, economy={**f.economy, **dict(zip(keys, shares, strict=True))})
        return prices.unit_floor(defs, config, seen, good, market, wage, rate)

    return dict(zip(keys, min(product((fac.FULL, 0), repeat=len(keys)), key=cost), strict=True))


def refresh(island: IslandState, defs: Defs, config: GameConfig) -> None:
    """止まっている施設の燃料と肥料の割合を、1 単位を安く作れるほうにする（雇用の段の初め。
    facilities.refresh_fuel・refresh_fertilizer の後）。"""
    if not config.get("firms").get(SWITCH, False) or not island.has_economy:
        return
    stopped = [(f, keys) for f in island.facilities if (keys := idle_shares(defs, f))]
    if not stopped:
        return
    rates = freight.rates_of(island, defs, config, [f for f, _ in stopped])
    for f, keys in stopped:
        shares = cheaper_shares(defs, config, f, keys, island.economy.prices, rates[f.id])
        f.economy.update({key: share for key, share in shares.items() if share < fac.FULL})
