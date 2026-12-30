"""民営の機械化などの工事を、今の売れ行きで審査する決まり（FM-99、firms.grade_expected_sales、台帳 W-390）の
判定の測り。腕は 2 つ（--arm）で、切り替え 1 つだけを替える:

- off: 切（既定のまま）
- on: 入

数え方は w364_dig.py と grade_watch.py（段階工事の着工・完成・倒産）で、前の記録の回し next-fixes-1229 の
grade の腕と同じ。どちらも読むだけで、計算は変えない。

    python judge_run.py --scenario plan --seed 5 --turns 500 --name w390-on-plan-s5 --arm on
"""

from __future__ import annotations

import json
import sys
from typing import Any

import fish_watch
import grade_watch
import w364_dig as dig

from hakoniwa_core import simulate

SWITCH = "firms.grade_expected_sales"
ARMS = {"off": False, "on": True}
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
}


def main(argv: list[str]) -> int:
    arm, _ = dig.take(argv, "--arm")
    name, _ = dig.take(argv, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--name と --arm off|on が要る")
    dig.ARMS = {arm: (True, True)}  # dig が自分で置く 2 つ（上限の見直しと仕入れ）は、土台でもう入
    used: dict[str, Any] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for key, value in BASE.items():
            if game.config.get(key) != value:
                found = game.config.get(key)
                raise SystemExit(f"土台が違う: {key} = {found!r}（{value!r} のはず）")
        dig.set_switch(game.config.raw, SWITCH, ARMS[arm])
        used.update({key: game.config.get(key) for key in BASE})
        return game

    simulate.load_game = load_game
    counts, fish = grade_watch.install(), fish_watch.install()
    code = dig.main(argv)
    if code == 0:  # どの切り替えで回したかを、出力に残す
        with open(f"{name}.dig.json", encoding="utf-8") as fh:
            out = json.load(fh)
        out["switches"] = used | out["switches"]
        with open(f"{name}.dig.json", "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
        grade_watch.save(counts, name)
        fish_watch.save(fish, name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
