"""W-324 調べ: 世界を地域で 2 つの圏に分け、trade.far_import の切／入で 圏の中の払い・外貨・取引を比べる。
使い方: python probe.py --seed 1 --turns 150 --far 0|1 --out x.json [--islands 50]
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import defaultdict


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--turns", type=int, default=150)
    ap.add_argument("--islands", type=int, default=50)
    ap.add_argument("--far", type=int, default=0)
    ap.add_argument("--split", default="x")  # x: 東西, one: 割らない
    ap.add_argument("--frac", type=float, default=0.5)
    ap.add_argument("--every", type=int, default=25)
    ap.add_argument("--out", required=True)
    ap.add_argument("--set", action="append", default=[])  # section.key=value
    a = ap.parse_args()

    from hakoniwa_core import measure
    from hakoniwa_core.autoplan import ORDER_PENDING, plan_trade  # noqa: F401
    from hakoniwa_core.game import load_game
    from hakoniwa_core.modules import trade as trade_mod
    from hakoniwa_core.state.generate import generate_world
    from hakoniwa_core.trade import blocs as trade_blocs
    from hakoniwa_core.trade import money as fxmoney
    from hakoniwa_core.trade import fx as fxrates
    from hakoniwa_core.trade import traders
    import hakoniwa_core.autoplan as ap_mod

    game = load_game(None)
    defs, config = game.defs, game.config
    config.raw["trade"]["far_import"] = bool(a.far)
    for s in a.set:
        k, v = s.split("=")
        sec, key = k.split(".")
        config.raw[sec][key] = json.loads(v)
    world = generate_world(a.seed, a.islands, config, defs)

    orig_plan_trade = ap_mod.plan_trade

    def split_plan_trade(world, defs_, config_):
        if a.split == "one":
            return orig_plan_trade(world, defs_, config_)
        ready = [
            i for i in world.island_ids()
            if world.islands[i].has_economy and ap_mod.trade.started(world.islands[i])
        ]
        if len(ready) < 2:
            return {}
        ready.sort(key=lambda i: (world.islands[i].wx, i))
        if a.split == "angle":
            import math
            cx = sum(world.islands[i].wx for i in ready) / len(ready)
            cy = sum(world.islands[i].wy for i in ready) / len(ready)
            ang = sorted(ready, key=lambda i: (math.atan2(world.islands[i].wy - cy, world.islands[i].wx - cx), i))
            k = -(-len(ang) // 3)
            sides = (ang[:k], ang[k : 2 * k], ang[2 * k :])
        elif a.split == "three":
            n = len(ready)
            sides = (ready[: n // 3], ready[n // 3 : 2 * n // 3], ready[2 * n // 3 :])
        else:
            half = int(len(ready) * a.frac)
            sides = (ready[:half], ready[half:])
        existing = {b["name"]: b for b in trade_blocs.blocs(world)}
        waiting = {
            i for i in ready
            if any(o.kind == "join_bloc" and o.status == ORDER_PENDING for o in world.islands[i].orders)
        }
        plans = {}
        for name, members in zip(("西圏", "東圏", "北圏")[: len(sides)], sides, strict=True):
            if len(members) < 2:
                continue
            bloc = existing.get(name)
            if bloc is None:
                if any(o.kind == "create_bloc" for i in members for o in world.islands[i].orders
                       if o.status == ORDER_PENDING):
                    continue
                founder = max(members, key=lambda i: (ap_mod.population_of(world.islands[i]), -i))
                plans.setdefault(founder, []).append(("create_bloc", {"name": name, "open": True}))
                continue
            for i in members:
                if i in waiting:
                    continue
                if i not in bloc["members"] and i not in bloc["applicants"]:
                    plans.setdefault(i, []).append(("join_bloc", {"bloc": bloc["id"]}))
        return plans

    measure.plan_trade = split_plan_trade

    # 払いの記録
    pay = defaultdict(float)
    ctx = {"bloc": None}
    R = trade_mod._Round
    orig_settle = R._settle_bloc

    def settle(self, bloc, *args, **kw):
        ctx["bloc"] = bloc
        try:
            return orig_settle(self, bloc, *args, **kw)
        finally:
            ctx["bloc"] = None

    R._settle_bloc = settle
    orig_transfer = trade_mod.fxmoney.transfer

    def transfer(world_, currency, src, dst, amount, reason, value, **kw):
        b = ctx["bloc"]
        if b is not None and reason == "trade":
            inside = src[0] in b["members"]
            pay["in" if inside else "out"] += value
            pay["n_in" if inside else "n_out"] += 1
        return orig_transfer(world_, currency, src, dst, amount, reason, value, **kw)

    trade_mod.fxmoney.transfer = transfer
    diag = defaultdict(int)
    orig_update = traders.update_targets

    def update_targets(island, defs_, config_, *rest, **kw):
        before = {}
        for f in traders.traders_of(island, config_):
            for g, it in traders.goods_of(f).items():
                before[(f.id, g)] = it.get("dir")
        out = orig_update(island, defs_, config_, *rest, **kw)
        for f in traders.traders_of(island, config_):
            for g, it in traders.goods_of(f).items():
                d = it.get("dir")
                b = before.get((f.id, g))
                if d == traders.IMPORT and traders.is_far(island, it.get("bm")):
                    diag["far_import_items"] += 1
                    if b == traders.EXPORT:
                        diag["flip_export_to_far"] += 1
                    if traders.is_planned(island):
                        diag["far_import_items_planned"] += 1
                if d == traders.EXPORT:
                    diag["export_items"] += 1
                elif d == traders.IMPORT:
                    diag["import_items"] += 1
        return out

    traders.update_targets = update_targets
    trade_mod.traders.update_targets = update_targets
    scenario = measure.SCENARIOS["plan"]
    rows = []
    t0 = time.time()
    for turn in range(1, a.turns + 1):
        measure.queue_scenario_orders(world, scenario, defs, config)
        game.engine.run_turn(world)
        for island in world.islands.values():
            island.scratch.clear()
            island.journal.clear()
            island.books.clear()
        if turn % a.every == 0:
            fx = 0
            for island in world.islands.values():
                rates = {k: int(v) for k, v in fxrates.rates(island).items()}
                fx += fxmoney.total_value(island, rates)
            bl = trade_blocs.blocs(world)
            rows.append({
                "t": turn,
                "pay_in": pay["in"], "pay_out": pay["out"],
                "n_in": pay["n_in"], "n_out": pay["n_out"],
                "fx_total": fx,
                "blocs": [len(b["members"]) for b in bl], "diag": dict(diag),
            })
            pay.clear(); diag.clear()
            print(rows[-1], f"{time.time() - t0:.0f}s", flush=True)
            json.dump({"args": vars(a), "rows": rows}, open(a.out, "w"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
