"""NPC ユーザーの電気と燃料の見通しの係（hakoniwa_core/npc/power.py）を、標準の計画と比べて回す。

    python tools/npc/power_trial.py --arm steam --scenario small --seed 1 --turns 480 --name s1

--arm standard は今の測りと同じ（どの島も標準の計画）。--arm steam は、どの島も NPC ユーザーの性格
「steam」（電気の係 → 標準の計画）で命令を並べる（貿易圏と戦争の守りは標準の計画の係の中で同じ）。
出力 <name>.json に、島ごと・年ごとの停電の割合（電力の不足率の年の平均）・発電の力・GDP・物価・
人口と、係の命令の数（着工・入札・探鉱）・入札の結果・探鉱の結果・関門の外れの数を書く。
測りの受付で回すので、どんな結果でも 0 で終わる。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from hakoniwa_core import measure, npc  # noqa: E402
from hakoniwa_core.autoplan import queue_orders  # noqa: E402
from hakoniwa_core.game import load_game  # noqa: E402
from hakoniwa_core.gate import START, Recorder  # noqa: E402
from hakoniwa_core.npc.personas import AUTOPLAN_REASON  # noqa: E402
from hakoniwa_core.state.generate import generate_world  # noqa: E402
from hakoniwa_core.trade import tenders as trade_tenders  # noqa: E402

YEAR = 12


def queue_steam(world, defs, config, counts: Counter) -> None:
    ids = sorted(i for i, isl in world.islands.items() if isl.has_economy)
    for i in ids:
        mem = world.islands[i].ext.get(npc.MEMORY_KEY)
        if not isinstance(mem, dict) or mem.get("persona") != npc.STEAM:
            world.islands[i].ext[npc.MEMORY_KEY] = {
                "version": npc.MEMORY_VERSION,
                "persona": npc.STEAM,
            }
    plans = npc.plan_world(world, ids, defs, config)
    for i, plan in plans.items():
        queue_orders(world.islands[i], plan.orders)
        world.islands[i].ext[npc.MEMORY_KEY] = plan.memory
        for (kind, payload), reason in zip(plan.orders, plan.reasons, strict=True):
            if reason != AUTOPLAN_REASON:
                key = kind if kind != "build" else f"build:{payload.get('facility')}"
                counts[f"{i}:{key}"] += 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--arm", choices=("standard", "steam"), required=True)
    p.add_argument("--scenario", default="small")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--turns", type=int, default=480)
    p.add_argument("--name", required=True)
    args = p.parse_args(argv)
    try:
        run(args)
    except Exception as exc:  # 受付が出力を集められるように、落ちても 0 で終わる
        Path(f"{args.name}.json").write_text(
            json.dumps({"name": args.name, "error": repr(exc)}, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"失敗: {exc!r}", file=sys.stderr)
    return 0


def run(args) -> None:
    game = load_game()
    scenario = measure.SCENARIOS[args.scenario]
    world = generate_world(args.seed, scenario.islands, game.config, game.defs)
    recorder = Recorder(world, game.defs, game.config)
    counts: Counter = Counter()
    years: dict[int, dict[str, dict[str, float]]] = {}
    acc: dict[int, Counter] = {}
    started = time.perf_counter()
    for _ in range(args.turns):
        if args.arm == "steam" and world.turn >= 1:
            # 建国の月（ターン 0→1）は場面の命令（貿易圏など）を同じに出す。2 か月目から
            # NPC ユーザーの頭
            queue_steam(world, game.defs, game.config, counts)
        else:
            measure.queue_scenario_orders(world, scenario, game.defs, game.config)
        game.engine.run_turn(world)
        recorder.record(world)
        for i, isl in world.islands.items():
            s = isl.stats
            a = acc.setdefault(i, Counter())
            a["n"] += 1
            for key in ("power.shortage", "power.capacity", "gdp", "cpi", "population"):
                a[key] += float(s.get(key, 0) or 0)
        if world.turn % YEAR == 0:
            year = world.turn // YEAR
            years[year] = {}
            for i, a in acc.items():
                n = a.pop("n") or 1
                years[year][str(i)] = {k: round(v / n, 4) for k, v in a.items()}
            acc = {}
        for isl in world.islands.values():
            isl.scratch.clear()
            isl.journal.clear()
            isl.books.clear()
    tenders = [
        {k: t.get(k) for k in ("buyer", "good", "qty", "cap", "state", "winner", "price")}
        for t in trade_tenders.tenders(world)
    ]
    islands = {
        str(i): {
            "resources": list(isl.resources),
            "explored": dict(isl.ext.get("explored", {})),
            "plan": (isl.ext.get(npc.MEMORY_KEY) or {}).get("power", {}).get("plan"),
            "power_plants": sum(
                1
                for f in isl.facilities
                if f.kind in ("thermal_power_plant", "hydro_power_plant") and f.built
            ),
        }
        for i, isl in world.islands.items()
    }
    out = {
        "name": args.name,
        "arm": args.arm,
        "scenario": args.scenario,
        "seed": args.seed,
        "turns": args.turns,
        "seconds": round(time.perf_counter() - started, 1),
        "failures": len(recorder.failures(START, kinds=scenario.kinds)),
        "failures_all": len(recorder.failures(START)),
        "islands": islands,
        "years": years,
        "orders": dict(sorted(counts.items())),
        "tenders": tenders,
    }
    Path(f"{args.name}.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"{args.name}: {out['seconds']} 秒、外れ {out['failures']}")


if __name__ == "__main__":
    raise SystemExit(main())
