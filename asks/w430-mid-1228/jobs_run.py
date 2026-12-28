"""失業率が 20% を超える島×ターンが、輸入の直し（W-364）などを入にすると増えるわけを見る台本
（台帳 W-430。記録だけ。合格線は無い）。

腕（--arm）: どちらも、この版の既定のまま（PR #987 で入にするつもりだった 10 個がみな入。前の回しの on）に、
続ける決まりを当てない財だけを替えた形。half は trade.steady_home_cover を 1.0 → 0.5 にした形（島の作り手が、
いつもの買いの半分を作れる財は続けない）。needs は trade.steady_luxury_cover を 0.01 にした形（家計が後に回せる
買い物 = ぜいたく品と耐久財は、島に作り手がいれば続けない。ほかの財は on と同じ）。

書く物: release_run.py と同じ {name}.json・{name}.dig.json と、{name}.jobs.json。jobs.json は
cols（欄の名前）・rows（市場経済の島の 1 ターンに 1 行。cols の順の整数）・events（倒産・閉鎖・
民営の参入の [ターン, 島, 種類, 施設]）。人数の欄は 100 人、金額の欄（財ごとの輸入 imp. と
輸出 exp. も）は物価で割った 10 万、作った量 make. は初めの値段で数えた 10 万を 1 とする。cover. は、
輸入している財の、島の作り手の力 ÷ いつもの買い（％。輸入していなければ −1）。

    python jobs_run.py --scenario plan --seed 1 --turns 500 --name w430d-half-plan-s1 --arm half
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import measure, simulate
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.trade import traders
from hakoniwa_core.turn.engine import Engine

import release_run
import w364_dig as dig

OLD: dict[str, Any] = {  # #987 の前の既定
    "trade.steady_import": False,
    "trade.steady_keep_cut": False,
    "trade.steady_home_cover": 0.0,
    "trade.trader_expand": False,
    "loans.trade_rollover": False,
    "autoplan.power_cap_review": False,
    "power.staffing.enabled": False,
    "firms.entry_counts_imports": False,
    "market.works_price_slide": 0,
    "market.food_ask_by_demand": False,
}
POWER = ("autoplan.power_cap_review", "power.staffing.enabled", "firms.entry_counts_imports")
TRADE = ("trade.steady_import", "trade.steady_keep_cut", "trade.steady_home_cover")
TRADE += ("trade.trader_expand", "loans.trade_rollover")
FOOD = ("market.food_ask_by_demand",)
# 腕 → 入のままにする物
ARMS = {"on": tuple(OLD), "half": tuple(OLD), "needs": tuple(OLD)}
# 腕 → 上の 10 個のほかに替える物
EXTRA: dict[str, dict[str, Any]] = {
    "half": {"trade.steady_home_cover": 0.5},
    "needs": {"trade.steady_luxury_cover": 0.01},
}
PERSONS = ("labor", "employed", "subsistence", "jobless", "unreached.unemployed", "population")
SEATS = ("jobs.capacity", "jobs.wanted", "jobs.filled", "jobs.vacant", "jobs.sites")
IDLE = ("sales", "inputs", "power", "funds", "workers", "engineers")
IDLE += ("equipment", "halted", "war", "starting", "other")
MONEY = ("households", "housing", "construction", "government", "exports", "imports", "inventory")
STATS = {"wage.real": 1, "cpi": 10, "debt_ratio": 100, "policy_rate": 10, "food.ratio": 100}
STATS |= {"facilities": 1, "construction": 1, "politics.stability": 1}
EVENTS = ("facility_bankrupt", "facility_closed", "facility_closing", "private_entry")


def install(out: dict[str, Any], arm: str) -> None:
    load, run = simulate.load_game, Engine.run_turn
    prices: dict[int, dict[str, int]] = {}

    def loaded(*args, **kwargs):
        game = load(*args, **kwargs)
        for path, old in OLD.items():
            node = game.config.raw
            *head, last = path.split(".")
            for key in head:
                node = node[key]
            if last not in node or node[last] == old:
                raise SystemExit(f"土台が違う: {path} = {node.get(last)!r}")
            if path not in ARMS[arm]:
                node[last] = old
            out["switches"][path] = game.config.get(path)
        for path, value in EXTRA.get(arm, {}).items():
            node = game.config.raw
            *head, last = path.split(".")
            for key in head:
                node = node[key]
            if last not in node:
                raise SystemExit(f"土台が違う: {path} が無い")
            node[last] = value
            out["switches"][path] = game.config.get(path)
        defs = game.defs
        kinds = sorted(k for k, d in defs.facilities.items() if d.get("workers"))
        goods = sorted(defs.goods)
        out["kinds"], out["goods"] = kinds, goods
        out["cols"] = ["t", "i", "u", *PERSONS, *SEATS, *(f"idle.{c}" for c in IDLE)]
        out["cols"] += [f"cap.{k}" for k in kinds] + [f"work.{k}" for k in kinds]
        out["cols"] += [f"gdp.{k}" for k in MONEY] + [*STATS, "loans", "loans.arrears"]
        out["cols"] += [f"{way}.{g}" for way in ("imp", "exp", "make", "cover") for g in goods]
        return game

    def record(world, defs, config) -> None:
        for island in world.islands.values():
            if not island.has_economy or island.regime.get("economy") != "market":
                continue
            if island.id not in prices:
                prices[island.id] = initial_prices(defs, config, island.resources)
            base, s = prices[island.id], island.stats
            got = measure.jobs(island, defs, config) | measure.reach(island, defs, config)
            got |= {k: s.get(k, 0) for k in PERSONS if k not in got}
            real = 100 / s["cpi"] if s.get("cpi") else 0
            spent = measure.demand(island, config)
            row = [world.turn, island.id, round(s.get("unemployment", 0) * 10000)]
            row += [round(got.get(k, 0) / 100) for k in (*PERSONS, *SEATS)]
            row += [round(got.get(f"idle.{c}", 0) / 100) for c in IDLE]
            row += [round(got.get(f"kind.{k}.capacity", 0) / 100) for k in out["kinds"]]
            row += [round(got.get(f"kind.{k}.working", 0) / 100) for k in out["kinds"]]
            row += [round(spent.get(f"demand.{k}", 0) * real / 1e5) for k in MONEY]
            row += [round(s.get(k, 0) * scale) for k, scale in STATS.items()]
            row += [round(s.get(k, 0) * real / 1e5) for k in ("loans", "loans.arrears")]
            for way in ("import", "export"):
                row += [round(s.get(f"{way}.{g}", 0) * real / 1e5) for g in out["goods"]]
            for g in out["goods"]:
                row.append(round(s.get(f"production.{g}", 0) * base.get(g, 0) / 1e5))
            # 輸入している財の、島の作り手の力 ÷ いつもの買い（％、999 まで）。輸入していない財は −1
            power, usual = traders._home_power(island, defs), traders._usual_demand(island)
            for g in out["goods"]:
                if s.get(f"import.{g}", 0) <= 0:
                    row.append(-1)
                else:
                    row.append(min(999, 100 * power.get(g, 0) // max(1, usual.get(g, 0))))
            out["rows"].append(row)
            for entry in island.log:
                if entry.kind in EVENTS:
                    what = (entry.args or {}).get("facility")
                    out["events"].append([world.turn, island.id, entry.kind, what])

    def watched(self, world, *args, **kwargs):
        result = run(self, world, *args, **kwargs)
        record(world, self.defs, self.config)
        return result

    simulate.load_game = loaded
    Engine.run_turn = watched


def main(argv: list[str]) -> int:
    name, _ = dig.take(argv, "--name")
    arm, argv = dig.take(argv, "--arm")
    if not name or arm not in ARMS:
        raise SystemExit("--name と --arm on|half|needs が要る")
    out: dict[str, Any] = {"arm": arm, "switches": {}, "rows": [], "events": []}
    install(out, arm)
    code = release_run.dig.main([*argv, "--arm", "now"])
    with open(f"{name}.jobs.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    return code or int(not os.path.exists(f"{name}.jobs.json"))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
