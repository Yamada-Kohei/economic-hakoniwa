"""民営の機械化などの工事（台帳 W-390）の、融資の確かめを足した形の下調べ。判定の測りではない（どの形で作るかを選ぶため）。

- off: 今のまま（FM-99 は切）
- on: FM-99（工事の採算を、今の売れ行きで見る）だけ入
- use: on ＋ 機械は使う分だけ持つ（みなの施設。動かす分から先に機械で動かし、買い替えも使う分まで）
- lite: on ＋ 使う分だけで工事をした施設だけ、use と同じ持ち方をする
- lite20・lite30: lite ＋ 銀行は、工事の後に作る物の値段が 2 割・3 割下がっても利子と元金を払える時だけ貸す

    python forms_run.py --scenario plan --seed 301 --turns 360 --name stress-lite20-plan-s301 --arm lite20
"""

from __future__ import annotations

import json
import sys
from typing import Any

import grade_watch
import w364_dig as dig

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.turn.engine import Engine

SWITCH = "firms.grade_expected_sales"
# 腕: (FM-99, 機械の持ち方, 値段が下がる割合)
ARMS = {
    "off": (False, 0, 0.0),
    "on": (True, 0, 0.0),
    "use": (True, 1, 0.0),
    "lite": (True, 2, 0.0),
    "lite20": (True, 2, 0.2),
    "lite30": (True, 2, 0.3),
}
# 土台の値。違う版に当てたら止める
BASE: dict[str, Any] = {
    SWITCH: False,
    "firms.entry_counts_imports": True,
    "labor.pay_finishing_crew": True,
    "market.works_keep_needed": True,
    "power.staffing.enabled": True,
    "power.household_curve": False,
    "trade.steady_import": True,
    "trade.steady_goods": [],
    "household.food_from_savings": False,
}
GOODS = ("steel", "machinery", "fish", "meat", "wood", "cotton", "grain", "luxury_crop")


def main(argv: list[str]) -> int:
    arm, _ = dig.take(argv, "--arm")
    name, _ = dig.take(argv, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--name と --arm off|on|use|lite|lite20|lite30 が要る")
    dig.ARMS = {arm: (True, True)}
    used: dict[str, Any] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for key, value in BASE.items():
            if game.config.get(key) != value:
                found = game.config.get(key)
                raise SystemExit(f"土台が違う: {key} = {found!r}（{value!r} のはず）")
        dig.set_switch(game.config.raw, SWITCH, ARMS[arm][0])
        fac.BY_USE = ARMS[arm][1]
        fac.STRESS = ARMS[arm][2]
        used.update({key: game.config.get(key) for key in BASE})
        used["by_use"] = fac.BY_USE
        used["price_drop"] = fac.STRESS
        return game

    simulate.load_game = load_game
    counts = grade_watch.install()
    counts["made"] = {}
    counts["jobless"] = {}
    run = Engine.run_turn

    def turned(self, world, *args, **kwargs):
        result = run(self, world, *args, **kwargs)
        block = (world.turn - 1) // 50 * 50
        for island in world.islands.values():
            if not island.has_economy:
                continue
            for good in GOODS:
                key = f"{good}|{block}"
                made = island.stats.get(f"production.{good}", 0) or 0
                counts["made"][key] = counts["made"].get(key, 0) + made
            row = counts["jobless"].setdefault(str(block), [0, 0.0, 0])
            rate = island.stats.get("unemployment", 0) or 0
            row[0] += 1
            row[1] += rate
            row[2] += rate > 0.2
        return result

    Engine.run_turn = turned
    code = dig.main(argv)
    if code == 0:  # どの切り替えで回したかを、出力に残す
        with open(f"{name}.dig.json", encoding="utf-8") as fh:
            out = json.load(fh)
        out["switches"] = used | out["switches"]
        with open(f"{name}.dig.json", "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
        grade_watch.save(counts, name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
