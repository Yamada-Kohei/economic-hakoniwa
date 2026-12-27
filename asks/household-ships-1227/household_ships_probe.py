"""家計の電気の段の注文（LB-47 `power.household_curve`）の切と入で、船と外貨の様子を並べて見る（記録だけ。計算は変えない）。

switches-on4-1227 の補足（ネオン #9935: 外国の船に頼った量と運賃・船団の数と、外貨不足で止まった輸入の割合を、切と入で
並べて見る。合否の線には足さない）。前の測りの不合格は、船が減って貿易が止まる形だった。今は載らない荷を外国の船が
運ぶ（FX-88）ので、貿易が続いていても、船団が細って外国の船と外貨に頼る形になっていないかを見る。

腕: --arm off（main の既定のまま）、hc（家計の電気だけ入）。期間（1〜120・121〜300・301〜）ごとに数える:
- load: 船出した荷の重さ（トン）。own = 自分の国か、ほかの国の船。foreign = 外国の船
- foreign_freight: 外国の船に払った運賃 ÷ 物価指数 × 100
- ships・shipping: 船の数と海運業の数（島×ターンの和）
- flow・got・money: 商社の輸入の、流そうとした分・圏の市場に出せた分・外貨が足りずに止まった分（初めの値段の島々の
  平均で重みづけ。いくつもの圏に分けた注文は、圏ごとの分を足す）
- blocked: 外貨が足りずに止まった分のある島×ターン。importing: 輸入しようとした島×ターン

    python household_ships_probe.py --arm off|hc --scenario plan --seed 1 --turns 500 --name hs-off-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import simulate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.modules import trade as trade_mod
from hakoniwa_core.trade import is_shipping, traders
from hakoniwa_core.units import QUANTITY_SCALE

ARMS = {"off": False, "hc": True}


def period(t: int) -> str:
    return "t1_120" if t <= 120 else "t121_300" if t <= 300 else "t301_end"


def take(argv: list[str], flag: str) -> tuple[str, list[str]]:
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


class Record:
    def __init__(self) -> None:
        self.turn = 0
        self.weights: dict[str, int] = {}
        self.out: dict[str, dict[str, float]] = {}
        self.tried: set[int] = set()
        self.stopped: set[int] = set()

    def add(self, key: str, value: float) -> None:
        row = self.out.setdefault(period(self.turn), {})
        row[key] = row.get(key, 0) + value

    def install(self) -> None:
        me = self
        cls = trade_mod._Round
        order_of, ship = cls._import_order, cls._ship

        def import_order(rnd, island, f, entity, item, good, bloc, left, money_left):
            split = rnd.splits.get((island.id, f.id, good))
            if split is None:
                want = traders.import_want(rnd.config, item, traders.is_planned(island))
                flow = item["m"]
            else:
                want, flow = split.parts[bloc["id"]]
            order = order_of(rnd, island, f, entity, item, good, bloc, left, money_left)
            terms, _ = rnd._import_terms(island, good, bloc)
            flow = min(want, flow)
            if terms is None or flow <= 0:
                return order
            got = min(order.quantity if order is not None else 0, flow)
            z = me.weights.get(good, 0)
            me.add("flow", z * flow // QUANTITY_SCALE)
            me.add("got", z * got // QUANTITY_SCALE)
            me.tried.add(island.id)
            if item.get("why") == trade_mod.WHY_MONEY and flow > got:
                me.add("money", z * (flow - got) // QUANTITY_SCALE)
                me.stopped.add(island.id)
            return order

        def sail(rnd, seller, buyer, good, batches, *args, **kwargs):
            carrier = kwargs.get("carrier")
            qty = sum(q for _, q in batches)
            load = trade_mod.weight(rnd.defs, good, qty)
            me.add("load_foreign" if carrier is trade_mod.FOREIGN else "load_own", load)
            return ship(rnd, seller, buyer, good, batches, *args, **kwargs)

        cls._import_order, cls._ship = import_order, sail

    def before(self, world: Any, game: Any) -> None:
        self.turn = world.turn + 1
        self.tried, self.stopped = set(), set()
        if not self.weights:  # 決まった値段: 最初のターンの前の、島々の財の値段の平均（腕のあいだで同じ）
            sums: dict[str, list[int]] = {}
            for island in world.islands.values():
                prices = initial_prices(game.defs, game.config, base_resources(island))
                for good, price in prices.items():
                    sums.setdefault(good, []).append(price)
            self.weights = {g: sum(v) // len(v) for g, v in sums.items()}

    def after(self, world: Any, game: Any) -> None:
        self.add("turns", 1)
        self.add("importing", len(self.tried))
        self.add("blocked", len(self.stopped))
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            cpi = float(s.get("cpi", 0) or 0)
            if cpi:
                paid = float(s.get("trade.foreign_freight", 0) or 0)
                self.add("foreign_freight", paid * 100.0 / cpi)
            self.add("ships", float(s.get("ships", 0) or 0))
            self.add("shipping", sum(f.built and is_shipping(game.config, f) for f in island.facilities))


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    record = Record()
    record.install()
    original = simulate.load_game

    def load_game(path: Any = None) -> Any:
        game = original(path)
        if game.config.get("power.household_curve") is not False:
            raise SystemExit("power.household_curve が初めから入（切の腕が切にならない）")
        game.config.raw["power"]["household_curve"] = ARMS[arm]
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            record.before(world, game)
            report = run(world)
            record.after(world, game)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    with open(f"{name}.hs.json", "w", encoding="utf-8") as fh:
        json.dump({"arm": arm, "args": rest, "periods": record.out}, fh, ensure_ascii=False)
    print("simulate の戻り値", code, arm)
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".hs.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
