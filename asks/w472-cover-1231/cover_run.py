"""計画経済の国の国営の商社のお金の判定の測り。切り替えは 2 つ: 月の赤字を国庫が残らず埋める形（台帳 W-472、FX-133
`trade.planned_loss_cover`）と、輸出する物を買う自国のお金を切らさない形（台帳 W-459、FX-127 `trade.planned_export_cash`。
足りない分は、外貨を売らずに国の銀行から借りる）。腕は off（今の既定）・cover（FX-133 だけ入）・both（両方入）。
計算は変えず、数えるだけ。

出力は <名前>.json（simulate --gate）・.w444.json（食べ物・停電・失業・倒産）・.cash.json（体制 × 期間の実質の額、国営の商社が買いたかった
額と買えた額）・.flow.json（20 ターンごとの、国営の商社の外貨と自国のお金の出入り）。額は物価指数で割った自国通貨。

    python cover_run.py --arm both --scenario plan --seed 186 --turns 500 --name w472c-both-full-plan-s186
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import simulate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.trade import traders
from hakoniwa_core.units import money_of

import flow
import w444_planned_probe as probe

# 腕 → (FX-127, FX-133)
ARMS = {"off": (False, False), "cover": (False, True), "both": (True, True)}
SWITCHES = ("planned_export_cash", "planned_loss_cover")
STATS = {
    "gdp": "gdp",
    "treasury": "treasury",
    "debt": "debt",
    "subsidy": "fiscal.out.price_gap_subsidy",
    "loss": "trade.loss_subsidies",
    "holdings": "fx.holdings",
    "reserves": "fx.reserves",
    "furloughed": "labor.furloughed",
    "seated": "engineers.seated",
} | {
    k: f"gdp.spend.{k}"
    for k in ("households", "construction", "inventory", "warehouse", "exports", "imports")
}
PEOPLE = ("furloughed", "seated")  # 額でない数


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ARMS:
        raise SystemExit("--arm off|cover|both が要る")
    name = argv[argv.index("--name") + 1]
    tables = ("cells", "money", "made", "made_by", "sent", "came", "asked", "got", "kinds", "notes")
    out: dict[str, Any] = {"arm": arm, "turns": 0} | {t: {} for t in tables}
    original, orders, bought = simulate.load_game, traders.home_orders, traders.bought_home
    now: dict[str, Any] = {"turn": 0, "of": {}}
    month: dict[str, dict[int, int]] = {"asked": {}, "got": {}}
    first: dict[int, dict[str, int]] = {}

    def home_orders(island, defs, config, turn):
        found = orders(island, defs, config, turn)
        if turn == now["turn"] and traders.is_planned(island):
            prices = island.economy.prices
            month["asked"][island.id] = sum(
                money_of(prices.get(o.good, 0), o.qty) for o in found if o.side == "buy"
            )
            now["of"].update({id(f): island.id for f in island.facilities})
        return found

    def bought_home(f, good, qty, cost):
        who = now["of"].get(id(f))
        if who is not None:
            month["got"][who] = month["got"].get(who, 0) + cost
        return bought(f, good, qty, cost)

    def look(island: Any, turn: int, defs: Any, config: Any) -> None:
        regime = island.regime.get("economy")
        key = f"{regime}|{probe.period(turn)}"
        s = island.stats
        probe.add(out["cells"], key, 1)
        cpi = float(s.get("cpi", 0) or 0)
        if not cpi:
            return
        for label, stat in STATS.items():
            value = s.get(stat, 0) or 0
            if value:
                scale = 1.0 if label in PEOPLE else 100.0 / cpi
                probe.add(out["money"], f"{label}|{key}", value * scale)
        if island.id not in first:
            first[island.id] = initial_prices(defs, config, island.resources)
        base = first[island.id]
        for k, v in s.items():
            head, _, good = k.partition(".")
            if head == "production" and good in base:
                worth = money_of(base[good], v)
                probe.add(out["made"], key, worth)
                if regime == "planned":
                    probe.add(out["made_by"], f"{good}|{probe.period(turn)}", worth)
        if regime != "planned":
            return
        for table, head in (("sent", "export."), ("came", "import.")):
            for k, v in s.items():
                if k.startswith(head):
                    probe.add(out[table], f"{k[7:]}|{probe.period(turn)}", v * 100.0 / cpi)
        for table, values in month.items():
            probe.add(out[table], key, values.get(island.id, 0) * 100.0 / cpi)
        if turn % 30 == 0:
            for f in island.facilities:
                if f.built:
                    probe.add(out["kinds"], f"{f.kind}|{turn}", 1)
        for entry in island.log:
            probe.add(out["notes"], f"{entry.kind}|{probe.period(turn)}", 1)

    def load_game(path=None):
        game = original(path)
        raw = game.config.raw["trade"]
        for switch, value in zip(SWITCHES, ARMS[arm], strict=True):
            if raw[switch] is not False:  # 名前の無い版は KeyError で止まる
                raise SystemExit(f"trade.{switch} の既定が切でない版")
            raw[switch] = value
        flow.attach(game)
        run = game.engine.run_turn

        def run_turn(world):
            now["turn"] = world.turn + 1
            flow.NOW["turn"] = world.turn + 1
            now["of"].clear()
            month["asked"].clear()
            month["got"].clear()
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn, game.defs, game.config)
            flow.close(world, game.config)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    traders.home_orders, traders.bought_home = home_orders, bought_home
    code = probe.main(["--arm", "on", *argv])
    with open(f"{name}.cash.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    with open(f"{name}.flow.json", "w", encoding="utf-8") as fh:
        json.dump(flow.TABLE, fh, ensure_ascii=False)
    asked, got = (sum(v for k, v in out[t].items()) for t in ("asked", "got"))
    print("腕", arm, "国営の商社が買えた割合", round(got / asked, 3) if asked else None)
    return code or (0 if os.path.exists(f"{name}.flow.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
