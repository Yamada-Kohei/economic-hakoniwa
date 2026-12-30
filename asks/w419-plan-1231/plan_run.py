"""国の標準の計画が原料の量を見て工場を建てる・替える形（台帳 W-419・W-425。FX-122 `trade.plan_spare_amount` と GT-59
`autoplan.recipe_review`）を、3 つの腕で比べる。計算は変えず、game.yaml の値を替えるだけ。

腕: off（どちらも切）・gt（GT-59 だけ入）・both（両方とも入）

数えは w444_planned_probe.py（--arm on = 今の main の既定と同じ）をそのまま使い、<名前>.json と <名前>.w444.json を
同じ形で書く。足した数えは <名前>.plan.json（"体制" は planned / mixed / market、"期間" は 50 ターンごと）:
- waits: "財|種類|わけ|体制|期間" → 国営の工場（電力を作る物・育てる農場などを除く）が、電力のほかの原料の品切れ（input）か
  割高（input_price）で止まった施設×ターン
- state: "体制|期間" → 上と同じ条件の、国営の工場×ターン（分母）
- unmet: "分け|体制|期間" → [注文した額, 買えた額]（初めの値段で足した物。分けは inputs 工場の原料・build 工事・repair 直し・
  public 国の施設・household 家計）
- rush: 前のターンに圏の余り（spare）に原油が見えた国のうち、そのターンに原油を使う国営の工場を建て始めた国の数 →
  そうなったターンの数
- starts: "種類|体制" → 国営の工場を建て始めた数
- crude: "体制|期間" → [原油の売りに出た量, 約定, 買いたい量]
- refinery: "国営か民営|体制|期間" → [建っている製油所×ターン, 稼働した分（全力で 1）の和]
- output: "財|体制|期間" → 産出（石油燃料・化学品・原油）
- made: 島 → その島で作った事のある財

    python plan_run.py --arm gt --scenario plan --seed 181 --turns 500 --name w419-gt-full-plan-s181
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import w444_planned_probe as probe

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stops
from hakoniwa_core.economy import is_shut
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.state import OWNER_STATE
from hakoniwa_core.trade import traders

SWITCHES = {"fx": "trade.plan_spare_amount", "gt": "autoplan.recipe_review"}
ARMS = {"off": (), "gt": ("gt",), "both": ("fx", "gt")}
CRUDE = "crude_oil"


class Unmet:
    """買い注文のうち約定しなかった分（初めの値段で足す）。"""

    def __init__(self) -> None:
        self.side: dict[int, tuple] = {}  # 買い手の別の記録の id → (その記録, 分け → [注文, 約定])
        self.out: dict[str, list[float]] = {}
        by_group, left = market_mod._by_group, market_mod._with_left_out
        kinds = {
            market_mod.FACILITY: "inputs",
            market_mod.SITE: "build",
            market_mod.REPAIR: "repair",
        }

        def grouped(config, orders, filled, *rest):
            res = by_group(config, orders, filled, *rest)
            cats: dict[str, list[int]] = {}
            for k, (order, party) in enumerate(orders):
                if party.clearance or party.fuel_reserve or party.stockpile or party.export_plan:
                    continue
                g = market_mod.party_group(config, party)
                if g == market_mod.GROUP_HOUSEHOLD:
                    cat = "household"
                elif g in (market_mod.GROUP_PRIVATE, market_mod.GROUP_STATE):
                    cat = "public" if party.public else kinds.get(party.kind, "other")
                else:
                    continue
                row = cats.setdefault(cat, [0, 0])
                row[0] += order.quantity
                row[1] += filled[k] if k < len(filled) else 0
            self.side[id(res)] = (res, cats)
            return res

        def with_left_out(island, good, groups, *added):
            res = left(island, good, groups, *added)
            got = self.side.get(id(groups))
            if got is not None and got[0] is groups:
                self.side[id(res)] = (res, got[1])
            return res

        market_mod._by_group, market_mod._with_left_out = grouped, with_left_out

    def island(self, island: Any, key: str, start: dict[str, int]) -> None:
        for m in island.markets:
            got = self.side.get(id(m.buyers))
            if got is None or got[0] is not m.buyers:
                continue
            price = start.get(m.good) or m.price
            for cat, (want, bought) in got[1].items():
                row = self.out.setdefault(f"{cat}|{key}", [0.0, 0.0])
                row[0] += want * price
                row[1] += bought * price


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ARMS:
        raise SystemExit("--arm " + "|".join(ARMS) + " が要る")
    name = argv[argv.index("--name") + 1]
    tables = ("waits", "state", "unmet", "rush", "starts", "crude", "refinery", "output", "made")
    out: dict[str, Any] = {"arm": arm, "switches": {}, "turns": 0} | {t: {} for t in tables}
    unmet, made = Unmet(), {}
    known: dict[int, set[int]] = {}
    held: dict[str, Any] = {}
    original = simulate.load_game

    def bump(table: str, key: str, values: tuple[float, ...]) -> None:
        row = out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def look(island: Any, turn: int, config: Any, saw: bool) -> bool:
        """島 1 つを数える。返すのは、原油の余りを前のターンに見て、原油を使う国営の工場を建て始めたか。"""
        defs, regime = held["game"].defs, island.regime.get("economy")
        key, power = f"{regime}|{(turn - 1) // 50 * 50 + 1}", config.get("power.good")
        unmet.island(island, key, held["start"])
        goods = made.setdefault(island.id, set())
        for stat, value in island.stats.items():
            if stat.startswith("production.") and value:
                good = stat[11:]
                goods.add(good)
                if good in ("fuel", "chemicals", CRUDE):
                    probe.add(out["output"], f"{good}|{key}", value)
        for m in island.markets:
            if m.good == CRUDE:
                bump("crude", key, (m.supply, m.volume, m.demand))
        rushed, old = False, known.get(island.id)
        for f in island.facilities:
            spec = defs.facilities[f.kind]
            recipe = spec["recipes"].get(f.recipe, {})
            inputs, outputs = recipe.get("inputs", {}), recipe.get("outputs", {})
            if old is not None and f.id not in old and not f.built and f.owner == OWNER_STATE:
                probe.add(out["starts"], f"{f.kind}|{regime}", 1)
                rushed = rushed or (saw and CRUDE in inputs and power not in outputs)
            if f.kind == "refinery" and f.built:
                who = "国営" if f.owner == OWNER_STATE else "民営"
                bump("refinery", f"{who}|{key}", (1, f.operating_rate / 1000))
            if (
                f.owner != OWNER_STATE
                or not f.built
                or not fac.on_map(f)
                or fac.grow_turns(defs, f.kind, f.recipe)
                or power in outputs
                or is_shut(f)
            ):
                continue
            probe.add(out["state"], key, 1)
            reason, good = stops.split(f.status)
            if reason in (stops.INPUT, stops.INPUT_PRICE) and good and good != power:
                probe.add(out["waits"], f"{good}|{f.kind}|{reason}|{key}", 1)
        known[island.id] = {f.id for f in island.facilities}
        return rushed

    def load_game(path=None):
        game = original(path)
        held["game"] = game
        held["start"] = initial_prices(game.defs, game.config)
        for key, switch in SWITCHES.items():
            if game.config.get(switch) is not False:
                raise SystemExit(f"{switch} の既定が切でない版")
            probe.set_switch(game.config.raw, switch, key in ARMS[arm])
            out["switches"][switch] = game.config.get(switch)
        run = game.engine.run_turn

        def run_turn(world):
            saw = {
                i
                for i, island in world.islands.items()
                if any(CRUDE in (v.get("spare") or ()) for v in traders.views(island).values())
            }
            for i, island in world.islands.items():
                known.setdefault(i, {f.id for f in island.facilities})
            report = run(world)
            out["turns"] += 1
            count = 0
            for i, island in world.islands.items():
                if island.has_economy:
                    count += look(island, world.turn, game.config, i in saw)
            probe.add(out["rush"], str(count), 1)
            unmet.side.clear()
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = probe.main(["--arm", "on", *argv])
    out["unmet"] = unmet.out
    out["made"] = {str(i): sorted(goods) for i, goods in sorted(made.items())}
    with open(f"{name}.plan.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("腕", arm, "原料待ち", sum(out["waits"].values()), "同じ月の着工", out["rush"])
    return code or (0 if os.path.exists(f"{name}.plan.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
