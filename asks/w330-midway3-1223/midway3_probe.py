"""輸送船の値段の上げ止め（FX-110）と商社の荷の数え方（FX-106）を、動いている世界の途中で入にしたときの比べの 3 回目
（w330-midway3-1223）。外貨が足りずに止まる輸入が本当に増えるかを、揺れの小さい形で見る。

1 本で 1 つの世界を回す。切のまま進め、BRANCHES のターンの終わりに世界の写しを取り、同じ写しから 6 通りの続きを
WINDOW ターンずつ回す（切の続きは、元の世界がそのまま進む分）:

- stay: 切のまま
- cap: 上げ止めだけ入（参考。増えた時に、上げ止めのせいか数え方のせいかを分ける）
- capgdp: 上げ止めと trade.cargo_at_cost.gdp を入
- capall: capgdp に trade.cargo_at_cost.profit も入（入にする時の形）
- j1・j2: 切のまま、trade.cost_markup だけを 0.1 → 0.101・0.099 にして揺らす（運賃が 0.1% 動くだけ。何も直して
  いないのに出る差の大きさを見る）

毎ターンの数、続きごとの品別の輸入（流そうとした・圏の市場に出せた・わけ別に止まった）、荷の数え方の記録
（cargo_record.py）を <名前>.json に、荷の数え方の島×ターンごとの行を <名前>.cargo.jsonl.gz に書く。

    python midway3_probe.py --scenario open --seed 1 --name mid3-open-s1
"""

from __future__ import annotations

import argparse
import gzip
import json
import math

from cargo_record import ROW, CargoRecord

from hakoniwa_core import gate, measure
from hakoniwa_core.economy import SEIZED
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import trade as trade_mod
from hakoniwa_core.simulate import snapshot_dict, world_digest, world_from_snapshot_dict
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import (
    is_shipping,
    is_trader,
    orders,
    shipping_of,
    ships,
    started,
    traders,
    world_state,
)
from hakoniwa_core.units import QUANTITY_SCALE

BRANCHES = (240, 360)
WINDOW = 120
# 名前 → 上げ止め・荷の数え方の gdp・profit・trade.cost_markup に掛ける倍
ARMS = {
    "stay": (False, False, False, 1.0),
    "cap": (True, False, False, 1.0),
    "capgdp": (True, True, False, 1.0),
    "capall": (True, True, True, 1.0),
    "j1": (False, False, False, 1.01),
    "j2": (False, False, False, 0.99),
}


def games():
    out = {}
    for arm, (cap, gdp, profit, markup) in ARMS.items():
        game = load_game(None)
        trade = game.config.raw["trade"]
        trade["foreign_carrier"]["caps_ship_price"] = cap
        trade["cargo_at_cost"]["gdp"] = gdp
        trade["cargo_at_cost"]["profit"] = profit
        trade["cost_markup"] *= markup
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
        self.flows = [0.0, 0.0, 0.0]  # 流そうとした・圏の市場に出せた・外貨で止まった
        self.goods: dict[str, dict[str, float]] = {}  # 品 → {flow・got・わけ: 額}（続きごとに入れ替える）

    def flow(self, good, flow, got, why) -> None:
        """商社の輸入の注文 1 つ（決まった値段の額で足す）。"""
        z = self.weights.get(good, 0) / QUANTITY_SCALE
        row = self.goods.setdefault(good, {"flow": 0.0, "got": 0.0})
        row["flow"] += z * flow
        row["got"] += z * got
        if got < flow:
            row[why or "none"] = row.get(why or "none", 0.0) + z * (flow - got)
        self.flows[0] += z * flow
        self.flows[1] += z * got
        if why == trade_mod.WHY_MONEY:
            self.flows[2] += z * (flow - got)

    def top(self, island) -> float:
        """外国の船を借りるのと同じ費用になる船の値段（切の腕でも同じ式で出す）。"""
        rate, life = self.config.get("trade.foreign_carrier.rate"), self.config.get("trade.ship_life")
        run = ships._ship_run_cost(island, self.config)
        return rate * ships.abroad_price(island, self.defs, self.config) + (rate - 1) * run * life

    def row(self, world) -> dict:
        r = dict.fromkeys(
            (
                "own", "lent", "foreign", "short", "short_flag", "no_shipping", "watched", "over", "wanting",
                "wanting_over", "fleet", "output", "population", "paid_foreign", "paid_lent", "seized", "seized_all",
                "yards", "yards_idle", "yards_seized", "ships_made", "bloc_cargo", "bloc_ships",
            ),
            0.0,
        )
        r["t"], r["arrived"] = world.turn, self.arrived
        r["flow"], r["got"], r["money"] = self.flows
        self.arrived, self.flows = 0.0, [0.0, 0.0, 0.0]
        used = set()  # 外国の船を使った買い手の島
        for s in world_state(world).get("shipments", []):
            buyer, seller = world.islands.get(s["to"]), world.islands.get(s["from"])
            if s["loaded"] != world.turn or not s["ship"] or buyer is None or seller is None:
                continue
            kind = "foreign" if s.get("foreign") else "lent" if "carrier" in s else "own"
            r[kind] += s["load"] / 1000 * trade_mod.route_cells(buyer, seller)
            if kind == "foreign":
                used.add(buyer.id)
            if s.get("facility") is not None:  # 商社の荷（圏の市場で買った分）
                worth = self.weights.get(s["good"], 0) * sum(q for _, q in s["batches"]) / QUANTITY_SCALE
                r["bloc_cargo"] += worth
                if s["good"] == self.ship:
                    r["bloc_ships"] += worth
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
                r["seized_all"] += SEIZED in f.economy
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
    assert all(y - x >= a.window for x, y in zip(points, points[1:])), "分かれ目の間は窓より長く"
    scenario = measure.SCENARIOS[a.scenario]
    game = games()
    base = game["stay"]
    world = generate_world(a.seed, scenario.islands, base.config, base.defs)
    meter = Meter(world, base)
    rnd = trade_mod._Round
    land, import_order = rnd._deliver, rnd._import_order

    def counted_land(self, island, s, port):
        meter.arrived += meter.weights.get(s["good"], 0) * sum(q for _, q in s["batches"]) / QUANTITY_SCALE
        return land(self, island, s, port)

    def counted_order(self, island, f, entity, item, good, bloc, left, money_left):
        want = traders.import_want(self.config, item, traders.is_planned(island))
        order = import_order(self, island, f, entity, item, good, bloc, left, money_left)
        terms, _ = self._import_terms(island, good, bloc)
        flow = min(want, item.get("m", 0))
        if terms is not None and flow > 0:
            got = min(order.quantity if order is not None else 0, flow)
            meter.flow(good, flow, got, item.get("why"))
        return order

    rnd._deliver, rnd._import_order = counted_land, counted_order

    def step(w, g, record=None):
        measure.queue_scenario_orders(w, scenario, g.defs, g.config)
        g.engine.run_turn(w)
        if record is not None:
            record.turn(w, g.config, g.defs)
        for island in w.islands.values():
            island.scratch.clear()
            island.journal.clear()
            island.books.clear()

    branches: dict[str, dict[str, list]] = {str(t): {arm: [] for arm in ARMS} for t in points}
    goods: dict[str, dict[str, dict]] = {str(t): {} for t in points}
    cargo: dict[str, dict[str, dict]] = {str(t): {} for t in points}
    raw = gzip.open(f"{a.name}.cargo.jsonl.gz", "wt", encoding="utf-8")
    raw.write(json.dumps(["branch", "arm", *ROW]) + "\n")
    digests: dict[str, str] = {}
    same: dict[str, bool] = {}
    ends: dict[int, str] = {}

    def keep():
        """今の続きの品別の輸入（丸めて）を返し、数え直しを始める。"""
        out = {g: {k: round(v) for k, v in row.items()} for g, row in sorted(meter.goods.items())}
        meter.goods = {}
        return out

    def begin():
        """荷の数え方の記録を始める（続きごとに新しい部品。1 つずつ入れて外す）。"""
        record = CargoRecord()
        record.install()
        return record

    def finish(record, at, arm):
        record.remove()
        for line in record.rows:
            raw.write(json.dumps([int(at), arm, *line]) + "\n")
        return record.out

    record = None
    while world.turn < points[-1] + a.window:
        step(world, base, record)
        row = meter.row(world)
        for t in points:
            if t < world.turn <= t + a.window:
                branches[str(t)]["stay"].append(row)
            if world.turn == t + a.window:
                goods[str(t)]["stay"] = keep()
                cargo[str(t)]["stay"], record = finish(record, t, "stay"), None
        if world.turn in ends:
            same[str(world.turn - a.window)] = ends.pop(world.turn) == world_digest(world)
        if world.turn not in points:
            continue
        at = str(world.turn)
        digests[at] = world_digest(world)
        keep()
        copy = json.dumps(snapshot_dict(world), ensure_ascii=False)
        for arm in (*(x for x in ARMS if x != "stay"), *(["stay"] if a.check else [])):
            other, _ = world_from_snapshot_dict(json.loads(copy))
            if arm != "stay":
                record = begin()
            for _ in range(a.window):
                step(other, game[arm], record)
                row = meter.row(other)
                if arm != "stay":
                    branches[at][arm].append(row)
            seen = keep()
            if arm == "stay":
                ends[world.turn + a.window] = world_digest(other)
            else:
                goods[at][arm] = seen
                cargo[at][arm], record = finish(record, at, arm), None
        record = begin()  # 元の世界の、この後の WINDOW ターンの分
    out = {
        "scenario": a.scenario, "seed": a.seed, "window": a.window, "digests": digests, "same": same, "branches": branches,
        "goods": goods, "cargo": cargo,
    }
    raw.close()
    with open(f"{a.name}.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    done = all(len(rows) == a.window for b in branches.values() for rows in b.values())
    done = done and all(set(c) == set(ARMS) for c in cargo.values())
    print("分かれ目", digests, "写しの続きが同じ", same, "そろった", done, "最後のターン", world.turn, math.floor(row["fleet"]))
    return 0 if done else 1


if __name__ == "__main__":
    raise SystemExit(main())
