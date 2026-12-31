"""でたらめな命令を出す国の世界を回し、ターンの計算と命令の受け付けが例外で止まらないかを見る（次の本番の版の前の点検）。

夜の点検（hakoniwa_core/nightly.py、設計書 12 の GT-21）の「でたらめな国」をそのまま使う。50 島のうち 10 島が、
画面と同じ確かめを通ったでたらめな命令を毎ターン 0〜3 個出す。計算は変えない。

腕: next は版の既定のまま。all は、これから入にするかもしれない切り替え（下の COMING）を全部入にする。

    python rand_run.py --arm next --seed 20270101 --turns 300 --name rand31-next-s20270101
"""

import argparse
import json
import sys

from hakoniwa_core import nightly
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.turn import Engine

COMING = {
    "equipment.judge_as_repaired": True,
    "trade.plan_trader_expand": True,
    "household.food_from_savings": True,
    "population.jobless_go_home": True,
    "power.household_curve": True,
    "automation.return_when_short.enabled": True,
    "infrastructure.connect_first": True,
    "market.ask_follows_stock": True,
    "market.input_adjust": 0.5,
    "trade.plan_spare_amount": True,
    "autoplan.recipe_review": True,
    "military.buy_by_estimate": True,
}


def build(arm: str) -> tuple[Game, dict]:
    config = load_config(default_config_path())
    changed = {}
    if arm == "all":
        for key, value in COMING.items():
            *path, last = key.split(".")
            node = config.raw
            for part in path:
                node = node[part]
            assert last in node, key
            changed[key] = [node[last], value]
            node[last] = value
    defs = load_defs(config)  # 定義の読み込みが見る切り替えもあるので、替えてから読む
    registry = build_registry(defs)
    game = Game(
        config=config,
        defs=defs,
        registry=registry,
        engine=Engine(defs, config, registry),
        calendar=world_calendar(config),
    )
    return game, changed


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--arm", choices=("next", "all"), required=True)
    p.add_argument("--scenario", default="plan")
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--turns", type=int, required=True)
    p.add_argument("--name", required=True)
    a = p.parse_args()
    game, changed = build(a.arm)

    def save(result: dict) -> None:
        with open(f"{a.name}.json", "w", encoding="utf-8") as f:
            json.dump(result | {"arm": a.arm, "changed": changed}, f, ensure_ascii=False, indent=1)

    result = nightly.run_one("random", a.scenario, a.seed, a.turns, game, save)
    save(result)
    print("止まった" if result["stopped"] else "最後まで回った", result["turns_done"], "ターン", result["seconds"], "秒", "受け付けの誤り", len(result["accept_errors"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
