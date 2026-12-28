"""w393-form-tail-1228: 食べ物の作り手の直し MK-60 `market.food_share_sold_out`（台帳 W-393、「1 段まで」の形）の測り
w393-form-1228 の続き。300 ターンの場面のうち、最後のターンに食品工場が 1 つも無い島が入で増えていた 2 つの場面を、
同じ版・同じ種で 420 ターンまで延ばし、その増えが先も続くかを見る。設定の値を替えるだけで、計算は変えない。読むだけ。

- 腕: --arm off（既定のまま）・on（MK-60 だけ入）
- 数える物（どちらの腕も同じ。計画経済でない島だけ）:
  - ターンごとの、食品工場（建った物）が 1 つも無い島の番号と、そのうち電気が買いたい量の半分以上足りない島
  - 食品工場の参入・倒産・閉鎖（ターン・島・わけの種類）
  - ターンごとの、加工食品を買いたい人がいるのに売りが 1 つも無い島の数、食べられた割合が 0.95 未満の島の数

    python w393_tail_probe.py --arm off|on --scenario none --seed 19 --turns 420 --name w393t-on-none-s19
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import simulate
from hakoniwa_core.modules import market as mk

SWITCH = "market.food_share_sold_out"
ARMS = {"off": False, "on": True}
KIND, GOOD = "food_factory", "food"
DARK = 0.5  # 電気の足りない割合（power.shortage）がこれ以上なら「停電」
EVENTS = (
    "private_entry",
    "private_entry_small",
    "facility_bankrupt",
    "facility_closing",
    "facility_closed",
)


def take(argv: list[str], flag: str) -> tuple[str, list[str]]:
    if flag not in argv:
        return "", argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|on と --name が要る")
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "switch": [SWITCH, ARMS[arm]],
        "turns": 0,
        "islands": [],  # ターンごとの、計画経済でない島の数
        "none": [],  # ターンごとの、食品工場（建った物）が 1 つも無い島の番号
        "dark": [],  # 同じうち、停電の島の番号
        "no_offer": [],  # ターンごとの、加工食品を買いたい人がいるのに売りが無い島の数
        "underfed": [],  # ターンごとの、食べられた割合が 0.95 未満の島の数
        "events": [],  # [ターン, 島, 種類]（食品工場だけ）
    }
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        section, key = SWITCH.split(".")
        if key not in game.config.raw[section]:
            raise RuntimeError(f"{SWITCH} が設定に無い")
        game.config.raw[section][key] = ARMS[arm]
        if not mk.food_unmet_signal_on(game.config):
            raise RuntimeError("market.food_unmet_signal が切では、MK-60 は効かない")
        config, run = game.config, game.engine.run_turn

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            count = no_offer = underfed = 0
            none: list[int] = []
            dark: list[int] = []
            for i, island in sorted(world.islands.items()):
                if not island.has_economy or island.regime.get("economy") == "planned":
                    continue
                count += 1
                s = island.stats
                if not any(f.built and f.kind == KIND for f in island.facilities):
                    none.append(i)
                    if float(s.get("power.shortage", 0) or 0) >= DARK:
                        dark.append(i)
                for r in island.markets:
                    if r.good == GOOD and r.supply <= 0 < mk.unmet_demand(island, config, r):
                        no_offer += 1
                ratio = s.get("food.ratio")
                underfed += ratio is not None and ratio < 0.95
                for entry in island.log:
                    if entry.kind in EVENTS and (entry.args or {}).get("facility") == KIND:
                        out["events"].append([world.turn, i, entry.kind])
            out["islands"].append(count)
            out["none"].append(none)
            out["dark"].append(dark)
            out["no_offer"].append(no_offer)
            out["underfed"].append(underfed)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.w393t.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, arm, out["turns"], len(out["none"][-1]) if out["none"] else "-")
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{e}") for e in (".json", ".w393t.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
