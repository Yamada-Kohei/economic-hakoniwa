"""停電（W-254）の直しを、次に本番へ出す版の上で長い世界に当てて数える台本（w254-main-1228）。

- now: その版の既定のまま。前の回し release-next-hcoff-1228 と同じ計算になる事を確かめるための物
- fuel: 停電の直しの形。下の SWITCHES の 10 個だけを替える（どれも main に切のまま入っている）。商社が仕入れを
  続ける決まり（FX-111）は、発電所の燃料（石炭と燃料）だけに当てる。ほかの財の仕入れは今のまま

数え方は w364_dig.py のまま（release-next-hcoff-1228 と同じ欄）。

    python w254_main_run.py --scenario plan --seed 1 --turns 500 --name w254m-fuel-plan-s1 --arm fuel
"""

from __future__ import annotations

import json
import sys
from typing import Any

from hakoniwa_core import simulate

import w364_dig as dig

SWITCHES: dict[str, Any] = {
    "power.staffing.enabled": True,  # MK-57: 発電所が要る人数を雇う
    "power.staffing.engineers": True,  # MK-57 の 4 版: 技術者の席
    "power.fuel_reserve_in_demand": True,  # FM-97: 備えの買い足しを、商社の狙う量に数える
    "power.fuel_reserve_prepay": True,  # FM-97: 2 か月目の燃料の代金を残さない
    "autoplan.power_cap_review": True,  # GT-51: 電気料金の上限の見直し
    "firms.entry_counts_imports": True,  # FM-96: 輸入している燃料には空きがあると見る
    "trade.steady_import": True,  # FX-111: 売れている輸入の仕入れを続ける
    "trade.steady_goods": ["coal", "fuel"],  # FX-111 を当てる財
    "trade.trader_expand": True,  # W-308: 商社の建て増し
    "loans.trade_rollover": True,  # BK-59: 輸入の運転資金の借り換え
}
# 土台の値。違う版に当てたら止める
BASE: dict[str, Any] = {path: type(value)() for path, value in SWITCHES.items()} | {
    "trade.steady_keep_cut": False,
    "trade.steady_home_cover": 0.0,
    "power.household_curve": False,
    "market.works_keep_needed": False,
    "market.food_ask_by_demand": True,
}
ARMS: dict[str, dict[str, Any]] = {"now": {}, "fuel": SWITCHES}


def main(argv: list[str]) -> int:
    arm, _ = dig.take(argv, "--arm")
    name, _ = dig.take(argv, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--name と --arm now|fuel が要る")
    on = bool(ARMS[arm])
    dig.ARMS = {arm: (on, on)}  # dig が自分で置くのは、上限の見直しと仕入れの 2 つ
    used: dict[str, Any] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for path_, value in BASE.items():
            if game.config.get(path_) != value:
                raise SystemExit(
                    f"土台が違う: {path_} = {game.config.get(path_)!r}（{value!r} のはず）"
                )
        for path_, value in ARMS[arm].items():
            dig.set_switch(game.config.raw, path_, value)
        used.update({path_: game.config.get(path_) for path_ in BASE})
        return game

    simulate.load_game = load_game
    code = dig.main(argv)
    if code == 0:  # どの切り替えで回したかを、出力に残す
        with open(f"{name}.dig.json", encoding="utf-8") as fh:
            out = json.load(fh)
        out["switches"] = used | out["switches"]
        with open(f"{name}.dig.json", "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
