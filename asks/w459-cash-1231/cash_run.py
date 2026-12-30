"""計画経済の国の国営の商社が、輸出する物を買う自国のお金を切らさない形（台帳 W-459。FX-127 `trade.planned_export_cash`）の調べ（合否なし）。
育った世界では貿易と GDP が増え、小さな世界を初めから回すと計画経済の国の実質 GDP が 5% 下がった。50 島の世界を初めから回して、どちらになるかを見る。

腕（どれも FX-126 `trade.unsold_frees_capacity` は入）:
- base: FX-127 は切（今と同じ買い方）
- price: 公定価格で買う注文のお金を、公定価格と運賃の分だけ取り置く所だけ入（借りる額・外貨の売りは今のまま）
- cash: FX-127 の全部

数えは w444-planned-1230 の台本（w444_planned_probe.py。--arm on = 今の main の既定と同じ）をそのまま使い、足した数えを <名前>.cash.json に書く。
"体制|期間" ごとの和（額は物価指数で割った物、gdp は月）:
- cells・money（gdp・household の消費・工事・在庫・貿易・国庫・国債・値段の差の補助・外貨）
- made: 作った物を初めの値段で足した額、made_by: 計画経済の島の、財ごとの同じ額、sent・came: 計画経済の島の輸出・輸入の量を初めの値段で足した額
- asked・got: 国営の商社が島の市場で買いたかった額と買えた額
- kinds: 計画経済の島の、30 ターンごとの施設の種類の数、notes: 計画経済の島の知らせの種類の数

    python cash_run.py --arm cash --scenario plan --seed 141 --turns 500 --name w459-cash-plan-s141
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

import w444_planned_probe as probe

ARMS = ("base", "price", "cash")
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
        raise SystemExit("--arm base|price|cash が要る")
    name = argv[argv.index("--name") + 1]
    tables = ("cells", "money", "made", "made_by", "sent", "came", "asked", "got", "kinds", "notes")
    out: dict[str, Any] = {"arm": arm, "turns": 0} | {t: {} for t in tables}
    original, orders, bought = simulate.load_game, traders.home_orders, traders.bought_home
    keeps = traders.keeps_export_cash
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

    def price_only(island, config):  # 市場の段（注文のお金の取り置き）だけ入
        caller = sys._getframe(1).f_globals["__name__"]
        return caller == "hakoniwa_core.modules.market" and keeps(island, config)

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
        if arm == "price":
            traders.keeps_export_cash = price_only
        run = game.engine.run_turn

        def run_turn(world):
            now["turn"] = world.turn + 1
            now["of"].clear()
            month["asked"].clear()
            month["got"].clear()
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn, game.defs, game.config)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    traders.home_orders, traders.bought_home = home_orders, bought_home
    code = probe.main(["--arm", "on", *argv])
    with open(f"{name}.cash.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    asked, got = (sum(v for k, v in out[t].items()) for t in ("asked", "got"))
    print("腕", arm, "国営の商社が買えた割合", round(got / asked, 3) if asked else None)
    return code or (0 if os.path.exists(f"{name}.cash.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
