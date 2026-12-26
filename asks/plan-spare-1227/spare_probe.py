"""標準の計画が、使う国のまだ無い原料を見て工場を建てる形（FX-114、台帳 W-363）を測る台本（包み plan-spare-1227）。

腕（--arm）:

- off: trade.plan_sees_spare が切
- on: 入。圏に買い手がいなくて値段のない財も、ほかの加盟国の島の売り手（商社と海外の商人のほか）に売れ残りがあれば、
  標準の計画は「貿易で手に入る財」に数える

ほかの設定はどの腕も同じで、版の既定のまま。数える物は clgr-flow-1223 の台本（shared_probe.py・line_part.py）のままで、
{name}.probe.json に次の欄を足す（読むだけで、計算は変えない）:

- plants: ターン → 施設 → [国営の数, 民営の数]（世界の計。建っていて閉鎖の途中でない物。AT のターンだけ）
- rate: "施設|period" → [施設×ターン, 稼働率の和, 稼働率 5% 未満の数]
- crude: "売り手|period" → [原油の売りに出た量, 売れた量]
- fuel: period → [買いたかった量, 買えなかった量, 値段 ÷ 初めの値段の和, 島×ターン]（石油燃料）
- spare: "財|period" → [余っている財と書かれた島×ターン, うち標準の計画がそれでしか手に入らないと見る島×ターン]
- traders: "体制|period" → [商社×ターン, 倒産, 撤退]

    python spare_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name sp1-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import autoplan
from hakoniwa_core import facilities as fac
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.trade import island_state, traders
from hakoniwa_core.turn import Engine

import line_part as lp
import shared_probe as sp

FIX = "trade.plan_sees_spare"
BASE = (*sp.SWITCHES, "trade.bloc_average_buyers")  # どの腕でも入の物
ARMS = ("off", "on")
AT = (24, 36, 48, 60, 72, 96, 120, 180, 240, 300, 360, 420, 480)
PLANTS = (
    "refinery",
    "aluminium_smelter",
    "copper_smelter",
    "steel_mill",
    "auto_parts_plant",
    "automobile_plant",
    "machinery_plant",
    "chemical_plant",
    "oil_well",
    "mine",
)
TRADING = "trading"
sp.ARMS.clear()
sp.ARMS.update({arm: sp.SWITCHES for arm in ARMS})  # shared_probe の確かめ（段階と季節の流れが定義にあるか）に渡す


def make_game(arm: str, path: str | None) -> Game:
    config = load_config(path or default_config_path())
    for name in BASE:
        if config.get(name) is not True:
            raise SystemExit(f"土台が違う: {name} = {config.get(name)!r}")
    head, tail = FIX.split(".")
    if config.raw[head].get(tail) is not False:
        raise SystemExit(f"土台が違う: {FIX} = {config.raw[head].get(tail)!r}")
    config.raw[head][tail] = arm == "on"
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(
        config=config,
        defs=defs,
        registry=registry,
        engine=Engine(defs, config, registry),
        calendar=world_calendar(config),
    )


class Counts:
    """工場の数と動き、原料の売り手（読むだけ）。"""

    def __init__(self) -> None:
        self.out: dict[str, Any] = {k: {} for k in ("plants", "rate", "crude", "fuel", "spare", "traders")}

    def add(self, table: str, key: str, values: tuple) -> None:
        row = self.out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def count(self, world: Any, game: Game) -> None:
        period = lp.period(world.turn)
        plants: dict[str, list[int]] = {}
        for island in world.islands.values():
            if not island.has_economy:
                continue
            alive = 0
            for f in island.facilities:
                if not f.built:
                    continue
                alive += f.kind == TRADING
                if f.kind not in PLANTS or f.economy.get("closing"):
                    continue
                plants.setdefault(f.kind, [0, 0])[f.owner != "state"] += 1
                rate = f.operating_rate / fac.FULL
                self.add("rate", f"{f.kind}|{period}", (1, rate, int(rate < 0.05)))
            ends = [e for e in island.log if e.kind in sp.ENDS and (e.args or {}).get("facility") == TRADING]
            broke = sum(e.kind == "facility_bankrupt" for e in ends)
            self.add("traders", f"{lp.regime_of(island)}|{period}", (alive, broke, len(ends) - broke))
            self.markets(island, period, game)
            self.spare(island, period, game)
        if world.turn in AT:
            self.out["plants"][str(world.turn)] = plants

    def markets(self, island: Any, period: str, game: Game) -> None:
        for m in island.markets:
            if m.good == "crude_oil":
                for group, (offered, sold) in (m.sellers or {}).items():
                    self.add("crude", f"{group}|{period}", (offered, sold))
            elif m.good == "fuel":
                first = initial_prices(game.defs, game.config, autoplan.base_resources(island)).get("fuel") or 1
                unmet = m.unmet if m.unmet is not None else max(0, m.demand - m.volume)
                self.add("fuel", period, (m.demand, unmet, m.price / first, 1))

    def spare(self, island: Any, period: str, game: Game) -> None:
        views = traders.views(island)
        goods = set().union(*(v.get("spare", ()) for v in views.values())) if views else set()
        if not goods:
            return
        # 余りを抜いた写しで数え直してから、元の物に戻す（計算は変えない）
        state = island_state(island)
        state["blocs"] = {k: {n: x for n, x in v.items() if n != "spare"} for k, v in views.items()}
        without = autoplan._traded(island, game.config)
        state["blocs"] = views
        for good in goods:
            self.add("spare", f"{good}|{period}", (1, int(good not in without)))


def main(argv: list[str]) -> int:
    name, _ = lp.take(argv, "--name")
    counts = Counts()

    def build(arm: str, path: str | None) -> Game:
        game = make_game(arm, path)
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            counts.count(world, game)
            return report

        game.engine.run_turn = run_turn
        return game

    sp.make_game = build
    code = sp.main(argv)
    if os.path.exists(f"{name}.probe.json"):
        with open(f"{name}.probe.json", encoding="utf-8") as fh:
            out = json.load(fh)
        with open(f"{name}.probe.json", "w", encoding="utf-8") as fh:
            json.dump(out | counts.out, fh, ensure_ascii=False)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
