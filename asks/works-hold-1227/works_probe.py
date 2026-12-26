"""公共事業の次のターンの資材の見込みで、このターンに直す分を二重に数えない形（IN-46、台帳 W-406）を測る台本
（包み works-hold-1227）。

腕（--arm）:

- off: infrastructure.estimate_after_work が切
- on: 入。雇用の段で公共事業費から取り置く「次のターンの維持と新しい工事の資材の代金の見込み」を、このターンの工事で
  上がる分を足した整備度から数える

ほかの設定はどの腕も同じで、版の既定のまま。数える物は clgr-flow-1223 の台本（shared_probe.py・line_part.py）のままで、
{name}.probe.json に次の欄を足す（読むだけで、計算は変えない）。額は、その島のその月の公共事業費の月割りに対する割合:

- works: "体制|period" → [月割りのある島×ターン, 使った割合の和, 維持の資材の取り置き, 市場の段で要る維持の資材の代金,
  取り置いたのに要らなかった分（取り置き − 要る代金。0 より小さければ 0）, 新しい工事の資材の取り置き]
- sites: "体制|period" → [国の施設の工事のある島×ターン, うち賃金を取り置けなかった工事のある分, うちその工事の作業員が 0 人,
  うち月割りの余りが 5% を超える分, 工事×ターン, 工事の作業員の数の和]
- done: "体制|period" → [済んだ国の施設の工事, 済んだ民営の施設の工事]
- infra: "種類|period" → [島×ターン, 整備度（陸のマスの平均、%）の和]
- traders: "体制|period" → [商社×ターン, 倒産, 撤退]

    python works_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name wh1-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import CONSTRUCTION, funds
from hakoniwa_core.economy.freight import last_household
from hakoniwa_core.economy.prices import material_limit
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules import infrastructure as pw
from hakoniwa_core.turn import Engine
from hakoniwa_core.units import money_of, part, to_basis

import line_part as lp
import shared_probe as sp

FIX = "infrastructure.estimate_after_work"
BASE = (*sp.SWITCHES, "trade.bloc_average_buyers")  # どの腕でも入の物
OFF = ("trade.plan_sees_spare",)  # どの腕でも切の物（別の測り plan-spare-1227）
ARMS = ("off", "on")
KINDS = ("road", "rail", "water", "power")
LEFT = 0.05  # 月割りの余りがこの割合を超えれば「余っている」と数える
TRADING = "trading"
sp.ARMS.clear()
sp.ARMS.update({arm: sp.SWITCHES for arm in ARMS})  # shared_probe の確かめ（段階と季節の流れが定義にあるか）に渡す


def make_game(arm: str, path: str | None) -> Game:
    config = load_config(path or default_config_path())
    for name in BASE:
        if config.get(name) is not True:
            raise SystemExit(f"土台が違う: {name} = {config.get(name)!r}")
    for name in OFF:
        if config.get(name) is not False:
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
    """公共事業費の取り置きと国の工事（読むだけ）。"""

    def __init__(self) -> None:
        self.out: dict[str, Any] = {k: {} for k in ("works", "sites", "done", "infra", "traders")}
        self.month: dict[int, dict[str, int]] = {}  # 島 → このターンの取り置きと要る代金

    def add(self, table: str, key: str, values: tuple) -> None:
        row = self.out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def install(self) -> None:
        """雇用の段の取り置きと、市場の段が買う維持の資材を覚える。"""
        plan, wants = pw.plan, pw.wants

        def planned(island: Any, ctx: Any, upkeep: bool, wage: int, keep: int = 0) -> int:
            out = plan(island, ctx, upkeep, wage, keep)
            if island.has_economy:
                holds = (island.scratch.get(pw.WORKS) or {}).get("holds") or [0]
                self.month.setdefault(island.id, {})["upkeep" if upkeep else "build"] = holds[-1]
            return out

        def wanted(island: Any, ctx: Any, upkeep: bool, ordered_only: bool = False) -> dict[str, int]:
            out = wants(island, ctx, upkeep, ordered_only)
            if upkeep and not ordered_only and island.has_economy:
                width = to_basis(ctx.config.get("market.band"))
                total = 0
                for good, qty in out.items():
                    amount = money_of(material_limit(island, ctx.config, good, width), qty)
                    total += amount + part(amount, last_household(island, good))
                self.month.setdefault(island.id, {})["need"] = total
            return out

        pw.plan, pw.wants = planned, wanted

    def count(self, world: Any) -> None:
        period = lp.period(world.turn)
        for island in world.islands.values():
            if not island.has_economy:
                continue
            key = f"{lp.regime_of(island)}|{period}"
            self.works(island, key)
            for kind in KINDS:
                level = island.stats.get(f"infra.{kind}")
                if level is not None:
                    self.add("infra", f"{kind}|{period}", (1, level))
            alive = sum(f.built and f.kind == TRADING for f in island.facilities)
            ends = [e for e in island.log if e.kind in sp.ENDS and (e.args or {}).get("facility") == TRADING]
            broke = sum(e.kind == "facility_bankrupt" for e in ends)
            self.add("traders", key, (alive, broke, len(ends) - broke))
        self.month.clear()

    def works(self, island: Any, key: str) -> None:
        state = funds.fiscal_state(island)
        cap, used = state["caps"].get(CONSTRUCTION) or 0, state["used"].get(CONSTRUCTION, 0)
        month = self.month.get(island.id, {})
        if cap > 0:
            hold, need = month.get("upkeep", 0), month.get("need", 0)
            unused = max(0, hold - need)
            parts = (used, hold, need, unused, month.get("build", 0))
            self.add("works", key, (1, *(v / cap for v in parts)))
        sites = [f for f in island.facilities if not f.built and f.owner == "state" and not f.ext.get("private_entry")]
        if sites:
            short = [f for f in sites if f.ext.get("short_wages")]
            idle = any(f.workers == 0 for f in short)
            spare = bool(short) and cap > 0 and cap - used > LEFT * cap
            workers = sum(f.workers for f in sites)
            self.add("sites", key, (1, int(bool(short)), int(idle), int(spare), len(sites), workers))
        for e in island.log:
            if e.kind != "construction_done":
                continue
            f = island.facility_at(e.args["x"], e.args["y"])
            state_owned = f is None or f.owner == "state"
            self.add("done", key, (int(state_owned), int(not state_owned)))


def main(argv: list[str]) -> int:
    name, _ = lp.take(argv, "--name")
    counts = Counts()
    counts.install()

    def build(arm: str, path: str | None) -> Game:
        game = make_game(arm, path)
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            counts.count(world)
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
