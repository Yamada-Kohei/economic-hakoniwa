"""崩れの数え方の直し（台帳 P1、12-02）の数え直し台本。読むだけで、計算は変えない。

同じ台本を旧版（main）と新版（直しの枝）で回し、次を 1 本ごとに残す:

- 崩れの種類ごとの数（gate.Recorder.collapse_counts）と、新版だけの「技術の広まり」の数
  （trend_counts。旧版には無いので空）
- herding の当たりの中身（what。作る物が変わった替えか、作り方だけの替えか）
- 世界の最後の指紋（world_digest）と、100 ターンごとの指紋（計算が同じかを新旧で比べる）
- 消費財・小売り（と、数えられている財の比べに luxury_crop）の市場の様子を島ごとに:
  約定のない・買いたい人だけ・売りだけ・両方あって約定 0 のターン数と、一番長い続き、
  約定が買いたい量・売りたい量の 1 割に満たない（ごく少量だけ約定）ターン数と、一番長い続き、
  小売りの屋台が売ったターン数

使い方:
    python gate_recount_probe.py --scenario plan --seed 1 --turns 500 --out gate-plan-s1.json
"""

from __future__ import annotations

import argparse
import json
import time

from hakoniwa_core import measure
from hakoniwa_core.game import load_game
from hakoniwa_core.gate import Recorder
from hakoniwa_core.simulate import world_digest
from hakoniwa_core.state.generate import generate_world

GOODS = ("consumer_goods", "retail", "luxury_crop")
WEAK = 0.1  # 約定が min(買いたい量, 売りたい量) のこの割合に満たないなら「ごく少量」


class Streak:
    def __init__(self) -> None:
        self.now = 0
        self.best = 0
        self.turns = 0

    def step(self, on: bool) -> None:
        self.now = self.now + 1 if on else 0
        self.turns += int(on)
        self.best = max(self.best, self.now)

    def out(self) -> list[int]:
        return [self.turns, self.best]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--turns", type=int, required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    started = time.time()
    game = load_game(None)
    scenario = measure.SCENARIOS[args.scenario]
    world = generate_world(args.seed, scenario.islands, game.config, game.defs)
    recorder = Recorder(world, game.defs, game.config)
    classes = ("no_vol", "d_only", "s_only", "stuck", "weak", "stall")
    track: dict[str, dict[str, Streak]] = {}
    digests: dict[int, str] = {}
    for _ in range(args.turns):
        measure.queue_scenario_orders(world, scenario, game.defs, game.config)
        game.engine.run_turn(world)
        recorder.record(world)
        for iid, island in world.islands.items():
            if not island.has_economy:
                continue
            stalls = island.stats.get("retail.direct", 0) > 0
            for m in island.markets:
                if m.good not in GOODS:
                    continue
                t = track.setdefault(f"{iid}/{m.good}", {c: Streak() for c in classes})
                none = m.volume <= 0
                t["no_vol"].step(none)
                t["d_only"].step(none and m.demand > 0 and m.supply <= 0)
                t["s_only"].step(none and m.demand <= 0 and m.supply > 0)
                t["stuck"].step(none and m.demand > 0 and m.supply > 0)
                low = min(m.demand, m.supply)
                t["weak"].step(m.volume > 0 and low > 0 and m.volume < WEAK * low)
                t["stall"].step(none and stalls and m.good == "retail")
        if world.turn % 100 == 0:
            digests[world.turn] = world_digest(world)
    digests[world.turn] = world_digest(world)
    found = recorder.collapses()
    result = {
        "scenario": args.scenario,
        "seed": args.seed,
        "turns": args.turns,
        "counts": recorder.collapse_counts(),
        "trends": recorder.trend_counts() if hasattr(recorder, "trend_counts") else {},
        "found": [
            {k: c[k] for k in ("kind", "island", "first", "turns", "what")}
            for c in found
            if c["kind"] in ("herding", "no_trade")
        ],
        "trend_found": [
            {k: c[k] for k in ("kind", "island", "first", "turns", "what")}
            for c in (recorder.trends() if hasattr(recorder, "trends") else [])
        ],
        "digests": digests,
        # 島/財 → 種類 → [ターン数, 一番長い続き]
        "markets": {k: {c: s.out() for c, s in v.items()} for k, v in sorted(track.items())},
        "seconds": round(time.time() - started),
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
