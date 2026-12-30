"""次の本番の候補（main 7856dfcc5）で停電が増えたわけを、2 つの切り替えに分けて見る台本（cand-split-1230。記録だけ）。

今の本番（main 7d2d1c5f6）と候補の計算の違いは、PR #996 で既定を入にした 2 つだけ。腕（--arm）はその組み合わせ:

- off: どちらも切（今の本番と同じ計算）
- food: 食べ物が売り切れの時に、作り手が作る量を増やす決まり（MK-60、market.food_share_sold_out）だけ入
- fx: 国庫直轄の商社の外貨を分けて持つ決まり（FX-115、fx.split_treasury_trade）だけ入
- on: どちらも入（候補の既定のまま）

    python split_run.py --scenario plan --seed 1 --turns 500 --name cs-food-plan-s1 --arm food
"""

from __future__ import annotations

import json
import sys
from typing import Any

from hakoniwa_core import simulate

import grade_watch
import w364_dig as dig

FOOD, FX = "market.food_share_sold_out", "fx.split_treasury_trade"
ARMS = {"off": (False, False), "food": (True, False), "fx": (False, True), "on": (True, True)}


def main(argv: list[str]) -> int:
    arm, _ = dig.take(argv, "--arm")
    name, _ = dig.take(argv, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--name と --arm off|food|fx|on が要る")
    dig.ARMS = {arm: (False, False)}  # dig が自分で置く 2 つ（上限の見直しと仕入れ）は、既定の切のまま
    used: dict[str, Any] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for path_, value in zip((FOOD, FX), ARMS[arm], strict=True):
            if game.config.get(path_) is not True:
                raise SystemExit(f"土台が違う: {path_} が入でない")
            dig.set_switch(game.config.raw, path_, value)
            used[path_] = game.config.get(path_)
        return game

    simulate.load_game = load_game
    counts = grade_watch.install()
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
