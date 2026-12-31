"""民営の機械化などの工事を、今の売れ行きで審査し、機械は使う分だけそろえ、産出の値段が下がっても返せる時だけ
貸す形（FM-99・FM-104・BK-60、台帳 W-390）の判定の測り。腕は 2 つ（--arm）で、3 つを 1 組で替える:

- off: 3 つとも切（既定のまま）
- on: 3 つとも入（BK-60 は 0.3）

数え方は w364_dig.py と grade_watch.py で、1 回目の測り w390-judge-1230 と同じ（機械の割合の数えを足した）。
どちらも読むだけで、計算は変えない。

    python judge_run.py --scenario plan --seed 261 --turns 500 --name w390j-on-plan-s261 --arm on
"""

from __future__ import annotations

import sys
from typing import Any

from hakoniwa_core import simulate

import grade_watch
import w364_dig as dig

SWITCHES: dict[str, tuple[Any, Any]] = {  # 名前 → (切, 入)
    "firms.grade_expected_sales": (False, True),
    "firms.grade_by_use": (False, True),
    "loans.grade_price_drop": (0, 0.3),
}
ARMS = {"off": 0, "on": 1}

dig.EXPECTED = ()  # 数える台本が自分で替える 2 つは使わない（土台の既定のまま）
dig.CAP_SWITCH, dig.STEADY_SWITCH = "power.good", "market.inventory_turns"
put, dig.set_switch = dig.set_switch, lambda raw, path, value: None


def main(argv: list[str]) -> int:
    arm, _ = dig.take(argv, "--arm")
    name, _ = dig.take(argv, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--name と --arm off|on が要る")
    dig.ARMS = {arm: ("", "")}
    used: dict[str, Any] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for key, values in SWITCHES.items():
            if game.config.get(key) != values[0]:
                found = game.config.get(key)
                raise SystemExit(f"土台が違う: {key} = {found!r}（{values[0]!r} のはず）")
            put(game.config.raw, key, values[ARMS[arm]])
        used.update({key: game.config.get(key) for key in SWITCHES})
        return game

    simulate.load_game = load_game
    counts = grade_watch.install()
    code = dig.main(argv)
    if code == 0:  # どの切り替えで回したかを、出力に残す
        counts["switches"] = used
        grade_watch.save(counts, name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
