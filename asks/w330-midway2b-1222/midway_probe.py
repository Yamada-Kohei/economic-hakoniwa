"""輸送船の値段の上げ止め（FX-110）と荷の GDP の数え方（FX-106 の gdp）を、動いている世界の途中で入にしたときの
短い比べの 2 回目（w330-midway2b-1222）。

1 本で 1 つの世界を回す。切のまま進め、BRANCHES のターンの終わりに世界の写しを取り、同じ写しから 4 通りの続きを
WINDOW ターンずつ回す（切の続きは、元の世界がそのまま進む分）:

- stay: 切のまま
- on: 上げ止めと trade.cargo_at_cost.gdp を入（買い手のいない高い値段は、上限まで一度に下ろす。今度の直し）
- slow: on と同じで、一度に下ろす所（Market._ship_quote）だけを止める（1 回目の測りの形。直しの効きを見る）
- j1・j2: 切のまま、trade.cost_markup だけを 0.1 → 0.101・0.099 にして揺らす（運賃が 0.1% 動くだけ。何も直して
  いないのに出る差の大きさを見る）

毎ターンの数を <名前>.json に書く。続きの始まりは同じ世界なので、500 ターン通しの比べより揺れが小さい。

    python midway_probe.py --scenario open --seed 1 --name mid-open-s1
"""

from __future__ import annotations

import argparse
import json
import math

from hakoniwa_core import gate, measure
from hakoniwa_core.economy import SEIZED
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import trade as trade_mod
from hakoniwa_core.modules.market import Market
from hakoniwa_core.simulate import snapshot_dict, world_digest, world_from_snapshot_dict
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import (
    is_shipping,
    is_trader,
    orders,
    shipping_of,
    ships,
    started,
    world_state,
)
from hakoniwa_core.units import QUANTITY_SCALE

BRANCHES = (264, 300)
WINDOW = 48
ARMS = ("stay", "on", "slow", "j1", "j2")
CAPPED = ("on", "slow")
MARKUP = {"j1": 1.01, "j2": 0.99}


def games(names):
    out = {}
    for arm in names:
        game = load_game(None)
        trade = game.config.raw["trade"]
        trade["foreign_carrier"]["caps_ship_price"] = arm in CAPPED
        trade["cargo_at_cost"]["gdp"] = arm in CAPPED
        trade["cargo_at_cost"]["profit"] = False
        trade["cost_markup"] *= MARKUP.get(arm, 1)
        out[arm] = game
    return out


class Meter:
    """1 ターンの終わりの世界から数える（どの腕も同じ式）。"""

    def __init__(self, world, game):
        self.config, self.defs = game.config, game.defs
        self.ship = game.config.get("trade.ship_good")
        islands = [i for i in world.islands.values() if i.has_economy]
        self.start = {i.id: initial_prices(self.defs, self.config, base_resources(i)) for i in islands}
        sums: dict[str, list[int]] = {}
        for prices in self.start.values():
            for good, price in prices.items():
                sums.setdefault(good, []).append(price)
        self.weights = {g: sum(v) / len(v) for g, v in sums.items()}  # 決まった値段: 初めの値段の島の平均
        self.arrived = 0.0

    def top(self, island) -> float:
        """外国の船を借りるのと同じ費用になる船の値段（切の腕でも同じ式で出す）。"""
        rate, life = self.config.get("trade.foreign_carrier.rate"), self.config.get("trade.ship_life")
        run = ships._ship_run_cost(island, self.config)
        return rate * ships.abroad_price(island, self.defs, self.config) + (rate - 1) * run * life

    def row(self, world) -> dict:
        r = dict.fromkeys(
            (
                "own", "lent", "foreign", "short", "short_flag", "no_shipping", "watched", "over", "wanting",
                "wanting_over", "fleet", "output", "population", "paid_foreign", "paid_lent", "seized",
                "yards", "yards_idle", "yards_seized", "ships_made", "seller",
            ),
            0.0,
        )
        r["t"], r["arrived"] = world.turn, self.arrived
        self.arrived = 0.0
        used = set()  # 外国の船を使った買い手の島
        for s in world_state(world).get("shipments", []):
            buyer, seller = world.islands.get(s["to"]), world.islands.get(s["from"])
            if s["loaded"] != world.turn or not s["ship"] or buyer is None or seller is None:
                continue
            kind = "foreign" if s.get("foreign") else "lent" if "carrier" in s else "own"
            r[kind] += s["load"] / 1000 * trade_mod.route_cells(buyer, seller)
            if kind == "foreign":
                used.add(buyer.id)
        r["short"] = len(used)
        for island in world.islands.values():
            if not island.has_economy:
                continue
            stats = island.stats
            cpi = float(stats.get("cpi", 0) or 0) or 100.0
            r["output"] += gate.real_output(stats, self.start[island.id])
            r["population"] += sum(tile.population for tile in island.tiles)
            r["paid_foreign"] += float(stats.get("trade.foreign_freight", 0) or 0) * 100 / cpi
            r["paid_lent"] += float(stats.get("trade.charter_paid", 0) or 0) * 100 / cpi
            r["ships_made"] += float(stats.get(f"production.{self.ship}", 0) or 0)
            for f in island.facilities:
                if orders.builds_ships(self.defs, self.config, f):
                    r["yards_seized"] += SEIZED in f.economy
                    r["yards"] += SEIZED not in f.economy
                    r["yards_idle"] += SEIZED not in f.economy and not orders.orders_of(f)
                if SEIZED in f.economy and (
                    is_shipping(self.config, f) or is_trader(self.config, f) or orders.builds_ships(self.defs, self.config, f)
                ):
                    r["seized"] += 1
            if not started(island):
                continue
            f = shipping_of(island, self.config)
            wants = False
            if f is None:
                r["no_shipping"] += 1
            else:
                r["fleet"] += ships.fleet(f) / QUANTITY_SCALE
                r["short_flag"] += bool((f.economy.get("ships_short") or [0])[-1])
                wants = f.economy.get("ships_wanted", 0) > 0
            if planning.is_planned(island, self.defs) and self.ship in planning.official(island):
                continue
            top, price = self.top(island), island.economy.prices.get(self.ship, 0)
            if top <= 0 or price <= 0:
                continue
            r["watched"] += 1
            r["over"] += price > 1.5 * top
            r["wanting"] += wants
            r["seller"] += wants and any(m.good == self.ship and m.volume > 0 for m in island.markets)
            r["wanting_over"] += wants and price > 1.5 * top
        return {k: round(v, 3) for k, v in r.items()}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--scenario", required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--name", required=True)
    # 手元の短い試しのときだけ変える（受付の回しは既定）
    p.add_argument("--branches", default=",".join(map(str, BRANCHES)))
    p.add_argument("--window", type=int, default=WINDOW)
    p.add_argument("--check", action="store_true", help="写しからの切の続きが、元の世界の続きと同じかも見る")
    a = p.parse_args()
    points = [int(x) for x in a.branches.split(",")]
    scenario = measure.SCENARIOS[a.scenario]
    game = games(ARMS)
    base = game["stay"]
    world = generate_world(a.seed, scenario.islands, base.config, base.defs)
    meter = Meter(world, base)
    land = trade_mod._Round._deliver

    def counted(self, island, s, port):
        meter.arrived += meter.weights.get(s["good"], 0) * sum(q for _, q in s["batches"]) / QUANTITY_SCALE
        return land(self, island, s, port)

    trade_mod._Round._deliver = counted
    drop, box = Market._ship_quote, {"slow": False}

    def quote(*args):
        if not box["slow"]:
            drop(*args)

    Market._ship_quote = staticmethod(quote)

    def step(w, g):
        measure.queue_scenario_orders(w, scenario, g.defs, g.config)
        g.engine.run_turn(w)
        for island in w.islands.values():
            island.scratch.clear()
            island.journal.clear()
            island.books.clear()

    branches: dict[str, dict[str, list]] = {str(t): {arm: [] for arm in ARMS} for t in points}
    digests: dict[str, str] = {}
    same: dict[str, bool] = {}
    ends: dict[int, str] = {}
    while world.turn < points[-1] + a.window:
        step(world, base)
        row = meter.row(world)
        for t in points:
            if t < world.turn <= t + a.window:
                branches[str(t)]["stay"].append(row)
        if world.turn in ends:
            same[str(world.turn - a.window)] = ends.pop(world.turn) == world_digest(world)
        if world.turn not in points:
            continue
        at = str(world.turn)
        digests[at] = world_digest(world)
        copy = json.dumps(snapshot_dict(world), ensure_ascii=False)
        for arm in (*ARMS[1:], *(["stay"] if a.check else [])):
            other, _ = world_from_snapshot_dict(json.loads(copy))
            box["slow"] = arm == "slow"
            for _ in range(a.window):
                step(other, game[arm])
                row = meter.row(other)
                if arm != "stay":
                    branches[at][arm].append(row)
            if arm == "stay":
                ends[world.turn + a.window] = world_digest(other)
        box["slow"] = False
    out = {
        "scenario": a.scenario, "seed": a.seed, "window": a.window, "digests": digests, "same": same, "branches": branches,
    }
    with open(f"{a.name}.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    done = all(len(rows) == a.window for b in branches.values() for rows in b.values())
    print("分かれ目", digests, "写しの続きが同じ", same, "そろった", done, "最後のターン", world.turn, math.floor(row["fleet"]))
    return 0 if done else 1


if __name__ == "__main__":
    raise SystemExit(main())
