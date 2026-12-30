"""計画経済の国の国営の商社が、輸出する物を買う自国のお金を切らさない形（台帳 W-459、FX-127 `trade.planned_export_cash`）の調べ 2（合否なし）。
w459-cash-1231 では、国営の商社が買いたい物をほぼ全部買えたのに、50 島の世界で計画経済の国の輸出が 0.70 倍・輸入が 0.79 倍に減り、
中央銀行の外貨が 2 倍を超えて積み上がった（ほかの国の持つ外貨は 0.6〜0.7 倍）。そのわけと、外貨の売り方を替えた形を見る。

腕（どれも FX-126 `trade.unsold_frees_capacity` は入）:
- base: FX-127 は切
- cash: w459-cash-1231 の cash と同じ（蓄えの目標を超えた外貨を、足りない自国のお金の分だけ全部売る）
- spare: 次の月の輸入に払う分の外貨は残し、それも超えた分だけ売る（差分のふだんの形）
- loan: 外貨は売らず、足りない分は国の銀行から借りる

数えは cash_run.py と同じ物に、<名前>.flow.json（20 ターンごとの、計画経済の国の国営の商社の外貨と自国のお金の出入り）を足す。
額は物価指数で割った自国通貨。

    python flow_run.py --arm spare --scenario plan --seed 141 --turns 500 --name w459f-spare-plan-s141
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import simulate
from hakoniwa_core.economy import export_plan
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.trade import traders
from hakoniwa_core.units import money_of

import flow
import w444_planned_probe as probe

ARMS = ("base", "cash", "spare", "loan")
STATS = {
    "gdp": "gdp",
    "treasury": "treasury",
    "debt": "debt",
    "subsidy": "fiscal.out.price_gap_subsidy",
    "holdings": "fx.holdings",
    "reserves": "fx.reserves",
    "sold": "fx.plan_sold",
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
        raise SystemExit("--arm base|cash|spare|loan が要る")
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
        for switch, value in (
            ("unsold_frees_capacity", True),
            ("planned_export_cash", arm != "base"),
        ):
            if raw[switch] is not False:  # 名前の無い版は KeyError で止まる
                raise SystemExit(f"trade.{switch} の既定が切でない版")
            raw[switch] = value
        if arm == "cash":  # 前の回しと同じ: 次の月の輸入の分も残さずに売る
            export_plan.import_payments = lambda *_: 0
        if arm == "loan":  # 外貨は売らない
            export_plan.cash_short = lambda *_: {}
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
