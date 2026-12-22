"""輸送船の値段の上げ止め（FX-110、trade.foreign_carrier.caps_ship_price）と、商社の荷を買った値段で数える
形（FX-106、trade.cargo_at_cost）を入にする前の、長い比べ（w330-ship-cap2-1222。w330-ship-cap-1222 の 2 回目）。

arm は 3 通り: base = 3 つとも切（main と同じ）、capgdp = 上げ止めと trade.cargo_at_cost.gdp が入、capall = capgdp に
trade.cargo_at_cost.profit も入。台本が設定の値を実行時に書き換える（版は同じ）。simulate を --gate --out つきで回し、
毎ターン数えた物を <名前>.cap.json に書く:

- 船の値段 ÷ 上限（外国の船を借りるのと同じ費用になる値段。切の arm でも同じ式で出す）: 151 ターン目から、
  船に公定価格のない島×ターンのうち 1.1・1.5・3・10 倍を超えた数と、海運業が船を買いに出ていた島×ターン
- 自分の船の運賃 ÷ 物価（151 ターン目から、海運業のある島×ターン）の分布（対数の区切り）。船を休まず使ったとき
  （full_own: 運航費と船の傷みを全部乗せた額。使い方の揺れが入らず、船の値段の動きだけが出る）と、実際の
  運賃（freight: 船の使い方でも動く）の 2 通り
- 船が足りずに荷を残した島×ターン、船団の隻数、前注文と引き渡し、海運業の差し押さえ、外国の船に払った運賃 ÷
  物価、造船所の費用 ÷ 上限
- 上げ止めが効いた回数（151 ターン目から）: 海運業が船の指値を決めた回数と、そのうちいつもの指値が上限を超えた回数。
  前注文のうち、上限の値段で頼んだ件数・造る費用の値段で頼んだ件数・造る費用より安く頼んだ件数と、どの造船所の費用も
  上限を超えて頼めなかった回数。外国の船の運賃を外国の値段で数えた島×ターン。切の arm では「効くはずだった回数」
- 造船所・商社・海運業の差し押さえ（施設の数）と、差し押さえのまま取り壊した数、そのほかでなくなった数
- 造船所（151 ターン目から）: 動いている造船所・前注文を持たない造船所・差し押さえ中の造船所（どれも造船所×ターン）と、
  造った船の数。差し押さえになった造船所を、前の 12 ターンに注文がなかった・造る費用ちょうどの注文だけだった・それより高い
  注文を受けていた、に分けた数
- 商社の輸送船: 着いた輸入の隻数、手元に船のある島×ターンと隻数の和（151 ターン目から）、廃棄した隻数
- 商社の輸入: 流そうとした分・圏の市場に出せた分・外貨で止まった分（初めの値段の島々の平均で重みづけ。151 ターン目から）
- 着いた輸入の荷（圏の市場・契約・援助、同じ重み、151 ターン目から）
- 最後の 50 ターンの平均の実質の産出（作った量 × 島の初めの値段。関門の gate.real_output）・実質 GDP・名目 GDP、最後の
  ターンの人口・物価指数（島の平均）

商社の荷の数え方（FX-106）の分は、cargo_record.py が <名前>.cargo.json と <名前>.cargo.jsonl.gz に書く。

    python ship_cap_probe.py --arm base|capgdp|capall --scenario plan --seed 1 --turns 500 --name sc2-capgdp-full-plan-s1
"""

from __future__ import annotations

import json
import math
import os
import sys
from collections import Counter

from hakoniwa_core import gate, simulate, stock
from hakoniwa_core.economy import SEIZED
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.modules.market import Market
from hakoniwa_core.trade import is_shipping, is_trader, orders, shipping_of, ships, started, traders
from hakoniwa_core.units import QUANTITY_SCALE, round_money

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cargo_record import (
    CargoRecord,  # 商社の荷の数え方の記録（同じ包みの cargo_record.py）
)

START = 151
LAST = 50
ARMS = {
    "base": (False, False, False),
    "capgdp": (True, True, False),
    "capall": (True, True, True),
}
OVER = (1.1, 1.5, 3.0, 10.0)
STEP = 16  # 分布の区切り: 2 倍を 16 に分ける
AGO = 12  # 差し押さえになった造船所の注文を、何ターン前まで見るか


def bucket(value: float) -> int:
    return math.floor(math.log2(value) * STEP) if value > 0 else -(10**6)


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    if arm not in ARMS:
        print("arm は", "・".join(ARMS), file=sys.stderr)
        return 1
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name", "--start"):
            skip = True
            continue
        rest.append(a)
    # 数え始めるターン（手元の短い試しのときだけ変える。受付の回しは既定の 151）
    start = int(argv[argv.index("--start") + 1]) if "--start" in argv else START
    out: dict = {
        "arm": arm,
        "args": rest,
        "start": start,
        "turns": 0,
        "watched": 0,  # 船の値段を見た島×ターン
        "over": dict.fromkeys(map(str, OVER), 0),
        "over_worst": [],  # 1.5 倍を超えた島ごとの [島, 超えたターンの数, 一番高い倍率, そのターン]
        "wanting": 0,  # 海運業が船を買いに出ていた島×ターン
        "wanting_over": 0,  # そのうち値段が上限の 1.1 倍を超えていた数
        "full_own": {},
        "freight": {},
        "ship_short": 0,
        "ship_short_all": 0,
        "no_shipping": 0,
        "fleet_sum": 0.0,
        "fleet_end": 0.0,
        "orders": 0,
        "ordered": 0.0,
        "delivered": 0.0,
        "bids": 0,  # 海運業が船の指値を決めた回数
        "bids_cut": 0,  # そのうち、いつもの指値が上限を超えた回数
        "orders_late": 0,  # 前注文の件数（数え始めてから）
        "orders_at_top": 0,  # そのうち、島の値段が上限を超えていた件数（入の arm では上限の値段で頼む）
        "orders_at_cost": 0,  # 造る費用の値段で頼んだ件数（島の値段より高い）
        "orders_below_cost": 0,  # 造る費用より安く頼んだ件数
        "refused": 0,  # 頼みたい船があり造船所もあるのに、どこの費用も上限を超えていた回数
        "foreign_cut": 0,  # 島の船の値段が外国の値段より高い島×ターン（入の arm では外国の値段で運賃を数える）
        "gone": {},  # "施設|seized・torn・left" → 差し押さえ・差し押さえのまま取り壊し・そのほかでなくなった施設の数
        "yards": 0,  # 動いている（差し押さえでない）造船所×ターン
        "yards_idle": 0,  # そのうち前注文を持たない
        "yards_seized": 0,  # 差し押さえ中の造船所×ターン
        "ships_made": 0.0,  # 造った船の数
        "yard_fail": {},  # 差し押さえになった造船所の数: none（注文なし）・cost（造る費用ちょうど）・more
        "ship_landed": 0.0,  # 商社の輸入の船が着いた隻数
        "ship_held": 0.0,  # 商社の手元の船の隻数の和
        "ship_held_turns": 0,  # 商社の手元に船がある島×ターン
        "ship_written": 0.0,  # 商社が廃棄した船の隻数（全部のターン）
        "foreign_freight": 0.0,
        "yard_cost": {},
        "flow": 0,
        "got": 0,
        "money": 0,
        "arrived": 0,
        "output": 0.0,
        "real_gdp": 0.0,
        "gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    full_own: Counter = Counter()
    freight: Counter = Counter()
    yard_cost: Counter = Counter()
    worst: dict[int, list] = {}
    box = {"t": 0}
    weights: dict[str, int] = {}
    start_prices: dict[int, dict[str, int]] = {}
    known: dict[tuple[int, int], list] = {}  # (島, 施設) → [造船所・商社・海運業, 差し押さえ中か, 見たターン]
    history: list[tuple[float, float, float]] = []
    taken: dict[tuple[int, int], tuple[int, bool]] = {}  # (島, 造船所) → 一番新しい注文のターンと、造る費用ちょうどか

    def top_price(island, defs, config) -> float:
        """外国の船を借りるのと同じ費用になる値段（ships.most_to_pay と同じ式。切の arm でも出す）。"""
        rate, life = config.get("trade.foreign_carrier.rate"), config.get("trade.ship_life")
        run_cost = ships._ship_run_cost(island, config)
        return rate * ships.abroad_price(island, defs, config) + (rate - 1) * run_cost * life

    def official(island, defs, config) -> bool:
        """船に公定価格がある島か（上げ止めは働かない）。"""
        return planning.is_planned(island, defs) and config.get("trade.ship_good") in planning.official(island)

    original_place = orders.place

    def place(island, defs, config, f, turn):
        look = turn >= start - AGO and not official(island, defs, config)
        yards = orders.yards(island, defs, config) if look else []
        want = orders.order_wanted(island, config, f, turn) if yards else 0
        costs = {y.id: orders._cost(island, defs, config, y, turn) for y in yards} if want > 0 else {}
        before = {y.id: len(orders.orders_of(y)) for y in yards}
        qty = original_place(island, defs, config, f, turn)
        if qty > 0:
            out["orders"] += 1
            out["ordered"] += qty / QUANTITY_SCALE
        if costs:
            top, market = round_money(top_price(island, defs, config)), island.economy.prices[config.get("trade.ship_good")]
            if min(costs.values()) > top and turn >= start:
                out["refused"] += 1
            for y in yards:
                for o in orders.orders_of(y)[before[y.id] :]:
                    taken[(island.id, y.id)] = (turn, o["price"] <= costs[y.id])
                    if turn < start:
                        continue
                    out["orders_late"] += 1
                    out["orders_at_top"] += market > top
                    out["orders_at_cost"] += o["price"] == costs[y.id] > market
                    out["orders_below_cost"] += o["price"] < costs[y.id]
        return qty

    orders.place = place
    original_limit = Market._ship_limit

    def limit(island, ctx, good, width):
        value = original_limit(island, ctx, good, width)
        if box["t"] >= start and not official(island, ctx.defs, ctx.config):
            settings = ctx.config.raw["trade"]["foreign_carrier"]
            kept, settings["caps_ship_price"] = settings["caps_ship_price"], False
            usual = original_limit(island, ctx, good, width)  # 上げ止めがないときの指値
            settings["caps_ship_price"] = kept
            out["bids"] += 1
            out["bids_cut"] += usual > round_money(top_price(island, ctx.defs, ctx.config))
        return value

    Market._ship_limit = staticmethod(limit)
    original_write_off = traders._write_off

    def write_off(island, config, f, good, item):
        have = stock.total(f.stock, good) if good == config.get("trade.ship_good") else 0
        done = original_write_off(island, config, f, good, item)
        if done:
            out["ship_written"] += have / QUANTITY_SCALE
        return done

    traders._write_off = write_off
    original_deliver = orders._deliver

    def deliver(island, defs, config, yard, o):
        out["delivered"] += o["qty"] / QUANTITY_SCALE
        return original_deliver(island, defs, config, yard, o)

    orders._deliver = deliver
    record = CargoRecord()
    record.install()
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        cap, gdp_cost, profit_cost = ARMS[arm]
        game.config.raw["trade"]["foreign_carrier"]["caps_ship_price"] = cap
        game.config.raw["trade"]["cargo_at_cost"]["gdp"] = gdp_cost
        game.config.raw["trade"]["cargo_at_cost"]["profit"] = profit_cost
        config, defs = game.config, game.defs
        ship = config.get("trade.ship_good")

        from hakoniwa_core.modules import trade as trade_mod

        rnd = trade_mod._Round
        import_order, land = rnd._import_order, rnd._deliver

        def counted_order(self, island, f, entity, item, good, bloc, left, money_left):
            want = traders.import_want(config, item, traders.is_planned(island))
            order = import_order(self, island, f, entity, item, good, bloc, left, money_left)
            if box["t"] < start:
                return order
            terms, _ = self._import_terms(island, good, bloc)
            flow = min(want, item.get("m", 0))
            if terms is None or flow <= 0:
                return order
            got = min(order.quantity if order is not None else 0, flow)
            z = weights.get(good, 0)
            out["flow"] += z * flow // QUANTITY_SCALE
            out["got"] += z * got // QUANTITY_SCALE
            if item.get("why") == trade_mod.WHY_MONEY:
                out["money"] += z * (flow - got) // QUANTITY_SCALE
            return order

        def counted_land(self, island, s, port):
            if box["t"] >= start:
                qty = sum(q for _, q in s["batches"])
                out["arrived"] += weights.get(s["good"], 0) * qty // QUANTITY_SCALE
                if s["good"] == ship and s.get("facility") is not None:
                    out["ship_landed"] += qty / QUANTITY_SCALE
            return land(self, island, s, port)

        rnd._import_order, rnd._deliver = counted_order, counted_land
        run = game.engine.run_turn

        def watch(island, t):
            """造船所・商社・海運業の差し押さえと、なくなった数。"""
            for f in island.facilities:
                kind = (
                    "trader"
                    if is_trader(config, f)
                    else "shipping"
                    if is_shipping(config, f)
                    else "yard"
                    if orders.builds_ships(defs, config, f)
                    else None
                )
                if kind is None:
                    continue
                row = known.setdefault((island.id, f.id), [kind, False, t])
                if kind == "yard" and t >= start:
                    out["yards_seized" if SEIZED in f.economy else "yards"] += 1
                    out["yards_idle"] += SEIZED not in f.economy and not orders.orders_of(f)
                if SEIZED in f.economy and not row[1]:
                    out["gone"][f"{kind}|seized"] = out["gone"].get(f"{kind}|seized", 0) + 1
                    if kind == "yard" and t >= start:
                        last, at_cost = taken.get((island.id, f.id), (-AGO, False))
                        how = "none" if t - last > AGO else "cost" if at_cost else "more"
                        out["yard_fail"][how] = out["yard_fail"].get(how, 0) + 1
                row[1], row[2] = SEIZED in f.economy, t

        def count(world):
            t = world.turn
            late = t >= start
            output = real = nominal = pop = cpi_sum = fleet = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                prices = start_prices.setdefault(
                    island.id, initial_prices(defs, config, base_resources(island))
                )
                output += gate.real_output(s, prices)
                cpi = float(s.get("cpi", 0) or 0)
                gdp = float(s.get("gdp", 0) or 0)
                nominal += gdp
                if cpi:
                    real += gdp * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(tile.population for tile in island.tiles)
                if late:
                    out["ships_made"] += float(s.get(f"production.{ship}", 0) or 0)
                f = shipping_of(island, config)
                if f is None:
                    if late and started(island):
                        out["no_shipping"] += 1
                else:
                    fleet += ships.fleet(f) / QUANTITY_SCALE
                    short = f.economy.get("ships_short", [])
                    if short and short[-1]:
                        out["ship_short_all"] += 1
                        out["ship_short"] += late
                watch(island, t)
                if not late or not started(island):
                    continue
                held = sum(stock.total(x.stock, ship) for x in island.facilities if is_trader(config, x))
                out["ship_held"] += held / QUANTITY_SCALE
                out["ship_held_turns"] += held > 0
                if cpi:
                    out["foreign_freight"] += (s.get("trade.foreign_freight", 0) or 0) * 100.0 / cpi
                    if f is not None:
                        freight[bucket(ships.freight_rate(island, defs, config, f) * 100.0 / cpi)] += 1
                        wear = ships._ship_wear(island, defs, config)
                        rate_full = ships._rate(config, ships._ship_run_cost(island, config), wear, 1.0)
                        full_own[bucket(rate_full * 100.0 / cpi)] += 1
                if official(island, defs, config):
                    continue
                top = top_price(island, defs, config)
                price = island.economy.prices.get(ship, 0)
                if top <= 0 or price <= 0:
                    continue
                ratio = price / top
                out["watched"] += 1
                out["foreign_cut"] += price > ships.abroad_price(island, defs, config)
                for limit in OVER:
                    out["over"][str(limit)] += ratio > limit
                if f is not None and f.economy.get("ships_wanted", 0) > 0:
                    out["wanting"] += 1
                    out["wanting_over"] += ratio > 1.1
                if ratio > 1.5:
                    row = worst.setdefault(island.id, [island.id, 0, 0.0, 0])
                    row[1] += 1
                    if ratio > row[2]:
                        row[2], row[3] = round(ratio, 2), t
                if t % 10 == 0:
                    for yard in orders.yards(island, defs, config):
                        cost = orders._cost(island, defs, config, yard, t)
                        yard_cost[bucket(cost / top)] += 1
            for key, (kind, was_seized, seen) in list(known.items()):
                if seen < t:  # このターンになくなった（造船所は、作る物を替えたときも入る）
                    how = f"{kind}|{'torn' if was_seized else 'left'}"
                    out["gone"][how] = out["gone"].get(how, 0) + 1
                    del known[key]
            history.append((output, real, nominal))
            tail = history[-LAST:]
            out["output"], out["real_gdp"], out["gdp"] = (sum(x[k] for x in tail) / len(tail) for k in range(3))
            out["population"], out["cpi_mean"] = int(pop), (cpi_sum / n if n else 0.0)
            out["fleet_sum"] += fleet
            out["fleet_end"] = fleet
            out["turns"] += 1

        def run_turn(world):
            if not weights:  # 決まった値段: 最初のターンの前の、島々の財の値段の平均（arm のあいだで同じ）
                sums: dict[str, list[int]] = {}
                for island in world.islands.values():
                    if island.has_economy:
                        for good, price in island.economy.prices.items():
                            if price > 0:
                                sums.setdefault(good, []).append(price)
                weights.update({g: sum(v) // len(v) for g, v in sums.items()})
            box["t"] = world.turn + 1
            report = run(world)
            count(world)
            record.turn(world, config, defs)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["full_own"] = {str(k): v for k, v in sorted(full_own.items())}
    out["freight"] = {str(k): v for k, v in sorted(freight.items())}
    out["yard_cost"] = {str(k): v for k, v in sorted(yard_cost.items())}
    out["over_worst"] = sorted(worst.values(), key=lambda r: -r[2])[:50]
    with open(f"{name}.cap.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    record.save(f"{name}.cargo.json", f"{name}.cargo.jsonl.gz")
    print("simulate の戻り値", code)
    # 受付は 0 以外を落ちとみて出力を取らないので、出力がそろっていれば 0 で終わる
    made = (f"{name}.json", f"{name}.cap.json", f"{name}.cargo.json", f"{name}.cargo.jsonl.gz")
    return 0 if all(os.path.exists(x) for x in made) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
