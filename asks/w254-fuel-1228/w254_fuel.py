"""停電（W-254）の直しを、発電所の燃料の仕入れだけを続ける形で、長い世界で数える台本（w254-fuel-1228。記録だけ。
合格線は無い）。

- off: 切（main の既定のまま）
- power: 前の回し w254-power2-1228 の形（比べて確かめるための物。この回しでは使わない）。商社の仕入れの直し
  （FX-111）を全部の財に当て、発電所の直し 6 つを足した物
- fuel: power から、FX-111 を石炭と燃料だけに当てる形へ替えた物（trade.steady_goods。取り分は引かず、島の作り手の
  力も見ない。w254-form7-1227 の腕 fx と同じ当て方）。ほかの財の仕入れは今のまま

書く物は w364_judge.py と同じ 3 つ（{name}.json・{name}.dig.json・{name}.why.json）。why.json に、発電所の備えと
技術者の席の空き（fuelwatch.py の piles・restock・state・seats）を足す。

    python w254_fuel.py --scenario plan --seed 1 --turns 500 --name w254r-fuel-plan-s1 --arm fuel
"""

from __future__ import annotations

import sys

import fuelwatch
import w364_judge as judge

ENGINEERS = "power.staffing.engineers"
SEEN = "power.fuel_reserve_in_demand"
PREPAY = "power.fuel_reserve_prepay"
FUELS = ["coal", "fuel"]

judge.TRIAL.update({ENGINEERS: False, SEEN: False, PREPAY: False})
POWER = judge.ARMS["all"] | {ENGINEERS: True, SEEN: True, PREPAY: True}
judge.ARMS = {
    "off": {},
    "power": POWER,
    "fuel": POWER | {judge.ONLY_GOODS: FUELS, judge.KEEP_CUT: False, judge.HOME_COVER: 0.0},
}
install_food = judge.foodwatch.install


def install(out, box):
    install_food(out, box)
    fuelwatch.install(out, box)


judge.foodwatch.install = install

if __name__ == "__main__":
    sys.exit(judge.main(sys.argv[1:]))
