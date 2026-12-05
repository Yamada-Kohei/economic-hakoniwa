"""NPC ユーザーの返事の係（性格 steam）を 40 年回し、標準の性格と比べる（2026-12-05）。

4 島の世界（Steam の一人用と同じ数）を、全部の島を NPC ユーザーとして plan_world で動かす。
返事の命令は Steam の置き場（hakoniwa_steam/npc.py）と同じく、繰り越した命令より先に並べる。
年ごとに島の実質 GDP（名目 GDP ÷ 物価指数）・失業率・食べ物の充足・契約の数を記録する。

使い方: python npc_replies_probe.py --arm standard|steam --seed 1 --turns 480 --name <名前>
出力: <名前>.json（年ごとの記録と終わりの要約）と raw/<名前>.jsonl（月ごと）。いつも 0 で終わる。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FRONT = {
    "accept_contract",
    "cancel_contract",
    "propose_contract",
    "accept_contract_change",
    "propose_contract_change",
    "sign_treaty",
    "refuse_treaty",
    "bid_tender",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=["standard", "steam"], required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--islands", type=int, default=4)
    ap.add_argument("--turns", type=int, default=480)
    ap.add_argument("--name", required=True)
    a = ap.parse_args()
    try:
        run(a)
    except Exception as e:  # 落ちても 0 で終わり、わけを残す
        import traceback

        Path(f"{a.name}.json").write_text(
            json.dumps({"name": a.name, "error": repr(e), "trace": traceback.format_exc()},
                       ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        print("error", e)
    return 0


def run(a) -> None:
    from hakoniwa_core import npc
    from hakoniwa_core.autoplan import queue_orders
    from hakoniwa_core.game import load_game
    from hakoniwa_core.state import OrderState
    from hakoniwa_core.state.generate import generate_world

    game = load_game()
    world = generate_world(a.seed, a.islands, game.config, game.defs)
    persona = npc.STEAM if a.arm == "steam" else npc.STANDARD
    raw_dir = Path("raw")
    raw_dir.mkdir(exist_ok=True)
    raw = open(raw_dir / f"{a.name}.jsonl", "w", encoding="utf-8")
    years: list[dict] = []
    monthly: dict[int, list[dict]] = {}
    unanswered_max = 0
    replies = {k: 0 for k in sorted(FRONT)}
    failed = 0
    started = time.monotonic()
    for _ in range(a.turns):
        plans = npc.plan_world(world, sorted(world.islands), game.defs, game.config,
                               persona=persona)
        for i, plan in plans.items():
            island = world.islands[i]
            island.ext[npc.MEMORY_KEY] = plan.memory
            front = [o for o in plan.orders if o[0] in FRONT] if a.arm == "steam" else []
            back = [o for o in plan.orders if o not in front]
            pending = [o.seq for o in island.orders if o.status == "pending"]
            first = min(pending) if pending else max([o.seq for o in island.orders] or [0]) + 1
            next_id = max([o.id for o in island.orders] or [0]) + 1
            if a.arm == "steam":  # 前の月から残った返事を、今月の返事より先に
                old = sorted((o for o in island.orders
                              if o.status == "pending" and o.kind in FRONT),
                             key=lambda o: (o.seq, o.id))
                base = first - len(old) - len(front)
                for j, o in enumerate(old):
                    o.seq = base + j
                first = base + len(old) + len(front)
            for j, (kind, payload) in enumerate(front):
                replies[kind] += 1
                island.orders.append(
                    OrderState(id=next_id + j, seq=first - len(front) + j, kind=kind,
                               payload=payload)
                )
            queue_orders(island, back)
        game.engine.run_turn(world)
        turn = world.turn
        for island in world.islands.values():
            failed += sum(
                1 for o in island.orders
                if o.executed_turn == turn and o.status == "failed" and o.kind in FRONT
            )
        contracts = world.ext.get("trade", {}).get("contracts", [])
        waiting = sum(1 for c in contracts if c["state"] == "proposed" and turn - c["created"] >= 2)
        unanswered_max = max(unanswered_max, waiting)
        row = {"turn": turn, "islands": {}}
        for i, island in world.islands.items():
            gdp = island.economy.gdp_history[-1] if island.economy.gdp_history else 0
            cpi = island.economy.cpi_history[-1] if island.economy.cpi_history else 1.0
            row["islands"][str(i)] = {
                "real_gdp": gdp / max(cpi, 1e-9),
                "unemployment": island.stats.get("unemployment", 0.0),
                "food": island.stats.get("food.ratio", 1.0),
                "burden": island.stats.get("bonds.burden", 0.0),
            }
        row["contracts_active"] = sum(1 for c in contracts if c["state"] == "active")
        row["unanswered"] = waiting
        raw.write(json.dumps(row) + "\n")
        monthly.setdefault((turn - 1) // 12, []).append(row)
        if turn % 12 == 0:
            rows = monthly.pop((turn - 1) // 12)
            year = {"year": turn // 12, "islands": {}}
            for i in world.islands:
                key = str(i)
                vals = [r["islands"][key] for r in rows if key in r["islands"]]
                year["islands"][key] = {
                    m: statistics.fmean(v[m] for v in vals)
                    for m in ("real_gdp", "unemployment", "food", "burden")
                }
            year["real_gdp_total"] = sum(v["real_gdp"] for v in year["islands"].values())
            year["food_min"] = min(v["food"] for v in year["islands"].values())
            year["contracts_active"] = rows[-1]["contracts_active"]
            years.append(year)
    raw.close()
    last5 = years[-5:]
    out = {
        "name": a.name,
        "arm": a.arm,
        "seed": a.seed,
        "turns": a.turns,
        "seconds": round(time.monotonic() - started, 1),
        "years": years,
        "summary": {
            "real_gdp_last5": statistics.fmean(y["real_gdp_total"] for y in last5),
            "food_min_40y": min(y["food_min"] for y in years),
            "unemployment_last5": statistics.fmean(
                statistics.fmean(v["unemployment"] for v in y["islands"].values()) for y in last5
            ),
            "unanswered_max": unanswered_max,
            "reply_orders": replies,
            "reply_orders_failed": failed,
            "contracts_active_end": years[-1]["contracts_active"],
        },
    }
    Path(f"{a.name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    print(json.dumps(out["summary"], ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
