"""国営の商社を命令「建設」で建て増せるようにし、扱える重さがいっぱいの月が続けば、計画経済の国の標準の計画がその命令を出す
形（台帳 W-482、FX-137 `trade.plan_trader_expand`）の判定の測り。腕は off（今の既定）・grow（入）。計算は変えず、数えるだけ。

切り替えは定義の読み込みが読む（国営の商社の規模の上限を定義に書く）ので、読み込みの前に値を替える。

出力は <名前>.json（simulate --gate）・.w444.json（停電・失業・倒産・実質 GDP）・.grow.json（下の表。体制は planned と other、
期間は 1〜60・61〜120・121〜180・181〜300・301〜）。額は物価指数で割った自国通貨。

- sum["名前|体制|期間"]: cells 島×月、gdp 実質 GDP、basic 実質 GDP に価格差の補給金を足し戻した額、gap 価格差の補給金、loss 残りの
  赤字の補填（FX-133）、exports・imports 輸出入の額、treasury 国庫、burden 利払いの重さの和、goods・short 買い手のいる財×月と
  足りない割合の和（家計・工場・工事などの買い手の全部。電気を除く）、imp_goods・imp_short そのうち島で作らない財、food_short
  食べ物の足りない割合の和、outage 電気の 5% を超えて足りない島×月、traders 商社×月、full 扱える重さの 9 割以上を使った商社×月、
  cap・vol 扱える重さと扱った重さ、owed 国営の商社の銀行からの借り（月の終わり）
- by["財|体制"]: 足りない割合の和（121 ターン目から）
- grown: 国営の商社の規模が変わった [ターン, 島, 施設, 規模]

    python grow_run.py --arm grow --scenario plan --seed 241 --turns 500 --name w482g-grow-full-plan-s241
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import banks, facility_entity
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.state import OWNER_STATE
from hakoniwa_core.trade import traders
from hakoniwa_core.turn import Engine

import w444_planned_probe as probe

ARMS = {"off": False, "grow": True}
FOOD = ("grain", "fish", "meat", "food")
STATS = {
    "gdp": "gdp",
    "gap": traders.PRICE_GAPS,
    "loss": traders.LOSS_COVERS,
    "exports": "gdp.spend.exports",
    "imports": "gdp.spend.imports",
    "treasury": "treasury",
}


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ARMS:
        raise SystemExit("--arm off|grow が要る")
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"arm": arm, "turns": 0, "sum": {}, "by": {}, "grown": []}
    size: dict[tuple[int, int], int] = {}

    def look(island: Any, turn: int, defs: Any, config: Any) -> None:
        who = probe.group(island)
        key = f"{who}|{probe.period(turn)}"

        def add(label: str, value: float) -> None:
            if value:
                probe.add(out["sum"], f"{label}|{key}", value)

        add("cells", 1)
        s = island.stats
        cpi = float(s.get("cpi", 0) or 0)
        scale = 100.0 / cpi if cpi else 0.0
        for label, stat in STATS.items():
            add(label, (s.get(stat, 0) or 0) * scale)
        add("basic", ((s.get("gdp", 0) or 0) + (s.get(traders.PRICE_GAPS, 0) or 0)) * scale)
        add("burden", s.get("bonds.burden", 0) or 0)
        made = {
            g
            for f in island.facilities
            if f.built and f.recipe
            for g, q in fac.outputs_of(defs, f).items()
            if q
        }
        for m in island.markets:
            if m.demand <= 0:
                continue
            if m.good == config.get("power.good"):
                add("outage", (m.demand - m.volume) * 20 > m.demand)
                continue
            lack = sum(sum(row[2:4]) for row in m.buyers.values())  # 売りが足りずに買えなかった量と、注文に出さなかった量
            part = min(1.0, lack / m.demand)
            add("goods", 1)
            add("short", part)
            if m.good in FOOD:
                add("food_short", part)
            if m.good not in made:
                add("imp_goods", 1)
                add("imp_short", part)
            if part and turn > 120:
                probe.add(out["by"], f"{m.good}|{who}", part)
        for f in traders.traders_of(island, config):
            volume = (traders.state_of(f).get("volume") or [0])[-1]
            room = traders.capacity(config, f)
            add("traders", 1)
            add("full", volume * 10 >= room * 9)
            add("cap", room)
            add("vol", volume)
            if f.owner != OWNER_STATE:
                continue
            loans = banks.loans_by_borrower(island, facility_entity(f.id))
            add("owed", sum(banks.outstanding(island, x) for x in loans) * scale)
            now = fac.size_of(f)
            if size.setdefault((island.id, f.id), now) != now:
                out["grown"].append([turn, island.id, f.id, now])
                size[island.id, f.id] = now

    def load_game(path=None):
        config = load_config(path or default_config_path())
        if config.raw["trade"]["plan_trader_expand"] is not False:  # 名前の無い版は KeyError で止まる
            raise SystemExit("trade.plan_trader_expand の既定が切でない版")
        for switch in probe.SWITCHES:
            if config.get(switch) is not True:  # 数えの台本が入にする 2 つ。今の既定と同じ
                raise SystemExit(f"{switch} の既定が入でない版")
        config.raw["trade"]["plan_trader_expand"] = ARMS[arm]
        defs = load_defs(config)
        registry = build_registry(defs)
        game = Game(
            config=config,
            defs=defs,
            registry=registry,
            engine=Engine(defs, config, registry),
            calendar=world_calendar(config),
        )
        limit = defs.facilities[config.get("trade.trader_facility")].get("state_max_size", 1)
        if (limit > 1) != ARMS[arm]:
            raise SystemExit(f"切り替えが定義に届いていない: {arm} {limit}")
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn, defs, config)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = probe.main(["--arm", "on", *argv])
    with open(f"{name}.grow.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    full, whole = (
        sum(v for k, v in out["sum"].items() if k.startswith(f"{label}|planned"))
        for label in ("full", "traders")
    )
    print("腕", arm, "いっぱいの月", int(full), "/", int(whole), "建て増し", len(out["grown"]))
    return code or (0 if os.path.exists(f"{name}.grow.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
