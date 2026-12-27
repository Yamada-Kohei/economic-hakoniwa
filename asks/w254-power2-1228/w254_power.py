"""停電（W-254）の残りのわけの直しを入れた形を、長い世界で数える台本（w254-power2-1228。記録だけ。合格線は無い）。

- off: 切（main の既定のまま）
- power: w364-judge-1228 の腕 all（商社の仕入れの直しと、発電所の直し 3 つ）に、次の 3 つを足した形
  - power.staffing.engineers: 技術者の席が空いた発電所へ、発電所でない施設から技術者が移る（MK-57 の 4 版）
  - power.fuel_reserve_in_demand: 発電所の燃料の備えの買いを、商社の狙う量と新しい工場の見込みに見せる（FM-97）
  - power.fuel_reserve_prepay: 2 か月目の燃料の代金を、備えの買いに使えるようにする（FM-97）

書く物は w364_judge.py と同じ 3 つ（{name}.json・{name}.dig.json・{name}.why.json）。why.json に、発電所の備えと
技術者の席の空き（fuelwatch.py の piles・restock・state・seats）を足す。

    python w254_power.py --scenario plan --seed 1 --turns 500 --name w254q-power-plan-s1 --arm power
"""

from __future__ import annotations

import sys

import fuelwatch
import w364_judge as judge

ENGINEERS = "power.staffing.engineers"
SEEN = "power.fuel_reserve_in_demand"
PREPAY = "power.fuel_reserve_prepay"

judge.TRIAL.update({ENGINEERS: False, SEEN: False, PREPAY: False})
judge.ARMS = {
    "off": {},
    "power": judge.ARMS["all"] | {ENGINEERS: True, SEEN: True, PREPAY: True},
}
install_food = judge.foodwatch.install


def install(out, box):
    install_food(out, box)
    fuelwatch.install(out, box)


judge.foodwatch.install = install

if __name__ == "__main__":
    sys.exit(judge.main(sys.argv[1:]))
