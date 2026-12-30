"""燃料を作る施設の自家発電（台帳 W-468。FM-106 `power.own_fuel.enabled`）を、切と入で比べる。計算は変えず、game.yaml の値を 1 つ替えるだけ。

数えは w444-planned-1230 の台本（w444_planned_probe.py。--arm on = 今の main の既定と同じ）をそのまま使い、<名前>.json と
<名前>.w444.json を同じ形で書く。足した数えは <名前>.own.json（"体制|期間" ごとの数）:
- cells: 島×ターン、dark30・dark90: 停電（要る電気のうち足りない割合）が 3 割以上・9 割以上の島×ターン
- dry: 燃料待ちで止まっている火力発電所のある島×ターン
- stuck: 停電が 9 割以上で、燃料待ちの火力発電所と、電気が無くて 1 割も動けない「燃料を作る施設」（炭鉱・製油所）が、どちらもある島×ターン
  （互いを待つ行き詰まり。線 ① の数）
- makers: 燃料を作る施設×ターン、own: そのうち自家発電が働いた数、burned: "財|体制|期間" → 燃やした量、made: 同 → 作った量（燃やした分を引いた後）
- price: "財|体制|期間" → [物価指数で割った値段の和, 島×ターン]（石炭・石油燃料・電気）
- why: "わけ|体制|期間" → 自家発電が働いた数を、送電網から電気が来なかったわけで分けた物（supply 電力不足・price 電気料金が
  高い・funds お金が足りない・no_grid 送電網につながっていない）
- plants_end: "種類|体制" → 最後のターンに建っている数（火力発電所・炭鉱・製油所）

    python own_run.py --arm on --scenario none --islands 24 --seed 161 --turns 300 --name w468-on-none24-s161
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import power_fuel
from hakoniwa_core.modules.production import Production

import w444_planned_probe as probe

FUELS = tuple(sorted(power_fuel.FUELS))
TABLES = (
    "cells",
    "dark30",
    "dark90",
    "dry",
    "stuck",
    "makers",
    "own",
    "why",
    "burned",
    "made",
    "price",
)


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ("off", "on"):
        raise SystemExit("--arm off|on が要る")
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"arm": arm, "switch": None, "turns": 0} | {t: {} for t in TABLES}
    out["plants_end"] = {}
    original, own_power = simulate.load_game, power_fuel.own_power
    held: dict[str, Any] = {"game": None, "burned": []}

    def counted(defs, config, recipe, rate, served, power):
        result = own_power(defs, config, recipe, rate, served, power)
        if result[1]:
            held["burned"].append((id(recipe), result[1]))
        return result

    market = Production._power_market

    def power_market(self, island, runs, ctx, power, unsold, short):
        served = market(self, island, runs, ctx, power, unsold, short)
        lonely = None
        for run in runs:
            got = served.get(run.f.id, run.rate)
            if got >= run.rate:
                continue
            if own_power(ctx.defs, ctx.config, run.recipe, run.rate, got, power)[1]:
                if lonely is None:
                    lonely = self._unplugged(island, ctx, power)
                why = "no_grid" if run.f.id in lonely else short.get(run.f.id, "supply")
                regime = island.regime.get("economy")
                probe.add(out["why"], f"{why}|{regime}|{probe.period(ctx.turn)}", 1)
        return served

    Production._power_market = power_market

    def look(island: Any, turn: int, last: bool) -> None:
        defs = held["game"].defs
        regime = island.regime.get("economy")
        key = f"{regime}|{probe.period(turn)}"
        dark = float(island.stats.get("power.shortage", 0) or 0)
        probe.add(out["cells"], key, 1)
        probe.add(out["dark30"], key, int(dark >= 0.3))
        probe.add(out["dark90"], key, int(dark >= 0.9))
        dry = held_back = False
        for f in island.facilities:
            if not f.built:
                continue
            outputs = fac.recipe_of(defs, f)["outputs"]
            goods = [g for g in FUELS if outputs.get(g, 0) > 0]
            if f.kind == "thermal_power_plant" and str(f.status).startswith("input"):
                dry = True
            if goods:
                probe.add(out["makers"], key, 1)
                if f.status in ("power", "no_grid") and f.operating_rate < fac.FULL // 10:
                    held_back = True
            if last and (goods or f.kind == "thermal_power_plant"):
                probe.add(out["plants_end"], f"{f.kind}:{f.recipe}|{regime}", 1)
        probe.add(out["dry"], key, int(dry))
        probe.add(out["stuck"], key, int(dry and held_back and dark >= 0.9))
        for good in (*FUELS, "electricity"):
            price, cpi = island.economy.prices.get(good), float(island.stats.get("cpi", 0) or 0)
            if price and cpi:
                row = out["price"].setdefault(f"{good}|{key}", [0.0, 0])
                row[0] += price * 100.0 / cpi
                row[1] += 1
            made = float(island.stats.get(f"production.{good}", 0) or 0)
            if made:
                probe.add(out["made"], f"{good}|{key}", made)

    def load_game(path=None):
        game = original(path)
        held["game"] = game
        spec = game.config.raw["power"]["own_fuel"]  # 名前の無い版は KeyError で止まる
        if spec["enabled"] is not False:
            raise SystemExit("power.own_fuel.enabled の既定が切でない版")
        spec["enabled"] = arm == "on"
        out["switch"] = game.config.get("power.own_fuel.enabled")
        turns = int(argv[argv.index("--turns") + 1])
        run = game.engine.run_turn

        def run_turn(world):
            held["burned"].clear()
            report = run(world)
            out["turns"] += 1
            when = probe.period(world.turn)
            for _, burned in held["burned"]:
                probe.add(out["own"], when, 1)
                for good, amount in burned.items():
                    probe.add(out["burned"], f"{good}|{when}", amount)
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn, world.turn >= turns)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game, power_fuel.own_power = load_game, counted
    code = probe.main(["--arm", "on", *argv])
    with open(f"{name}.own.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "腕",
        arm,
        "行き詰まり",
        {k: v for k, v in out["stuck"].items() if v},
        "自家発電",
        out["own"],
    )
    return code or (0 if os.path.exists(f"{name}.own.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
