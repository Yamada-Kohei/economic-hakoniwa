"""W-300（標準の計画は部品工場を先に、FM-76）の比べ。標準の場面で回し、島ごとの自動車工場と部品工場の
着工・完成のターン、自動車・部品の生産の合計、値段の最大の倍率、崩れの gate を出す。ゲームの計算は
変えない（読むだけ）。

使い方: python3 -X utf8 w300_probe.py probe --scenario plan --seed 1 --turns 300 --out x.json
"""

from __future__ import annotations

import argparse
import json
import sys


def probe(args: argparse.Namespace) -> int:
    from hakoniwa_core import measure
    from hakoniwa_core.economy.prices import initial_prices
    from hakoniwa_core.exploration import base_resources
    from hakoniwa_core.game import load_game
    from hakoniwa_core.gate import Recorder
    from hakoniwa_core.state.generate import generate_world

    game = load_game(None)
    defs, config = game.defs, game.config
    sc = measure.SCENARIOS[args.scenario]
    world = generate_world(args.seed, sc.islands, config, defs)
    recorder = Recorder(world, defs, config)
    initial = {i: initial_prices(defs, config, base_resources(isl)) for i, isl in world.islands.items()}
    first: dict[str, int] = {}
    produced = {"automobile": 0.0, "auto_parts": 0.0}
    peak: dict[str, float] = {}
    for _ in range(args.turns):
        measure.queue_scenario_orders(world, sc, defs, config)
        game.engine.run_turn(world)
        recorder.record(world)
        for iid, island in world.islands.items():
            for f in island.facilities:
                if f.kind in ("automobile_plant", "auto_parts_plant"):
                    first.setdefault(f"{iid}:{f.kind}:start", world.turn)
                    if f.built:
                        first.setdefault(f"{iid}:{f.kind}:done", world.turn)
            for good in produced:
                produced[good] += island.stats.get(f"production.{good}", 0)
            for m in island.markets:
                base = initial.get(iid, {}).get(m.good)
                if m.good in ("automobile", "auto_parts") and base:
                    peak[m.good] = max(peak.get(m.good, 0), m.price / base)
    islands = sorted({int(k.split(":")[0]) for k in first})
    car_first = waited = 0
    for i in islands:
        car, parts = first.get(f"{i}:automobile_plant:done"), first.get(f"{i}:auto_parts_plant:done")
        if car is not None and (parts is None or parts > car):
            car_first += 1
            waited += (parts if parts is not None else world.turn) - car
    out = {
        "scenario": args.scenario,
        "seed": args.seed,
        "turns": args.turns,
        "islands_with_plants": len(islands),
        "car_first": car_first,
        "car_waited_turns": waited,
        "cars_done": sum(1 for i in islands if f"{i}:automobile_plant:done" in first),
        "parts_done": sum(1 for i in islands if f"{i}:auto_parts_plant:done" in first),
        "produced": produced,
        "peak": peak,
        "first": first,
        "collapse_counts": recorder.collapse_counts(),
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(json.dumps({k: v for k, v in out.items() if k != "first"}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--scenario", required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--turns", type=int, default=300)
    p.add_argument("--out", required=True)
    p.set_defaults(func=probe)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
