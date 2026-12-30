"""貯金で食べる家計（LB-53 `household.food_from_savings`、台帳 W-446）と、止まる商社（FX-124
`trade.trader_keeps_capital`・FX-125 `trade.trader_keeps_payments`、台帳 W-449）の、直したい形が起きる場面の測り。
世界の側だけを場面に合わせ、計算は変えない（数えるのは読むだけ）。

- poor: 命令の無い世界（none）で、どの島も失業手当を初めから 0 にして回す。腕は切（off）と、LB-53 と
  貯金の尽きた失業者が村へ帰る切り替え（PO-75 `population.jobless_go_home`）の両方が入（on）
- stall: 命令の無い世界を --join ターン回し、その後は毎ターン、標準の計画の貿易圏の命令（plan_trade）だけを出して、
  全部の島を貿易圏に入れる。腕は FX-124 と FX-125 の両方が切（off）と入（on）

書く物: <名前>.json（simulate の --gate --out。崩れはここから読む）と <名前>.scene.json:
- hungry（poor）: 25 ターン目から、失業者（20 人以上）の食べた割合が 95% 未満だった島×月ごとの
  [ターン, 島, 計画経済か, わけ, 食べた割合, 要る栄養, 注文した栄養, 売りに出ていた栄養（取り分）, 貯金の月数, 人数]。
  わけ: money = 売りは要る量の 99% 以上あったのに、注文が 99% に届かなかった（お金が足りない）、goods = 売りが
  足りない、outbid = 売りも注文も足りていたのに買えなかった、none = 注文の記録が無い
- layers（poor）: 層 → [島×月, 95% 未満]
- traders（stall）: --join ターン目と終わりの、島ごとの [動いている商社の数, 商社の数, 計画経済か]
- trading（stall）: 圏に入ってからのターンごとの、輸入か輸出のあった島の数と、経済のある島の数
- busts・refunds・arrears（stall）: 商社の倒産・元手の出し直し（trader_refunded）の [ターン, 島, マス]、
  返済の遅れている商社×月
- by_turn: 毎ターンの全部の島の合計か平均（BY_TURN の順）

--curve を付けると、どちらの腕も家計の電気の段の注文（LB-47 `power.household_curve`）を入にする（名前は poor47）。

    python scene_probe.py --scene poor --arm on --seed 1 --name poor-on-s1
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from hakoniwa_core import autoplan, ledger, simulate, stops
from hakoniwa_core.economy import banks, facility_entity, household
from hakoniwa_core.economy import households as homes
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.modules import population

SWITCHES = {
    "poor": ("household.food_from_savings", "population.jobless_go_home"),
    "stall": ("trade.trader_keeps_capital", "trade.trader_keeps_payments"),
}
# 土台の値。違う版に当てたら止める（3 つの切り替えは main ではどれも切）
BASE: dict[str, Any] = {
    "household.food_from_savings": False,
    "population.jobless_go_home": False,
    "trade.trader_keeps_capital": False,
    "trade.trader_keeps_payments": False,
    "trade.steady_import": True,
    "power.staffing.enabled": True,
    "labor.pay_finishing_crew": True,
    "power.household_curve": False,
}
START = 25  # poor の数え始めのターン
FEW = 20  # この人数より少ない層は数えない
FULL = 0.99  # 要る栄養のこの割合に届けば足りたとみなす（取り分と注文の端数の分）
BY_TURN = (
    "turn", "islands", "gdp", "population", "employed", "jobless", "unemployment", "jobless_over20",
    "village", "fled", "starved", "support_paid", "happiness", "happy_jobs", "happy_food",
    "happy_food_quality", "happy_hunger", "politics", "cpi", "savings_months", "savings_n",
    "traders", "working", "arrears", "busts", "refunds", "imports", "exports", "dark",
    "went_home", "returned", "riot_halted",
)  # fmt: skip


def set_switch(raw: dict, name: str, value: bool) -> None:
    *path, last = name.split(".")
    for key in path:
        raw = raw[key]
    if last not in raw:
        raise SystemExit(f"切り替え {name} が無い版")
    raw[last] = value


class Watch:
    def __init__(self, game: Any, scene: str, join: int) -> None:
        self.defs, self.config, self.scene, self.join = game.defs, game.config, scene, join
        self.kind = game.config.get("trade.trader_facility")
        self.out: dict[str, Any] = {
            "scene": scene, "join": join, "columns": BY_TURN, "hungry": [], "layers": {},
            "traders": {}, "trading": [], "busts": [], "refunds": [], "arrears": 0, "by_turn": [],
        }  # fmt: skip

    def before(self, world: Any) -> None:
        """場面に合わせて、ターンの前に世界を整える。"""
        if self.scene == "poor":
            for island in world.islands.values():
                island.policy.unemployment_benefit = 0
        elif world.turn >= self.join:
            for iid, orders in autoplan.plan_trade(world, self.defs, self.config).items():
                autoplan.queue_orders(world.islands[iid], orders)

    def after(self, world: Any) -> None:
        turn, row = world.turn, dict.fromkeys(BY_TURN, 0.0)
        row["turn"] = turn
        trading = 0
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            cpi = float(s.get("cpi", 0) or 0)
            row["islands"] += 1
            row["gdp"] += float(s.get("gdp", 0) or 0) * 100 / cpi if cpi else 0.0
            row["cpi"] += cpi
            row["population"] += sum(t.population for t in island.tiles)
            row["employed"] += float(s.get("employed", 0) or 0)
            jobless = float(s.get("unemployment", 0) or 0)
            row["unemployment"] += jobless
            row["jobless_over20"] += jobless > 0.2
            row["village"] += float(s.get("subsistence", 0) or 0)
            row["fled"] += float(s.get("population.fled_to_villages", 0) or 0)
            row["starved"] += float(s.get("population.starved", 0) or 0)
            row["went_home"] += float(s.get("population.went_home", 0) or 0)
            row["returned"] += float(s.get("population.returned_to_towns", 0) or 0)
            row["support_paid"] += float(s.get("households.support", 0) or 0) * 100 / cpi if cpi else 0
            row["riot_halted"] += sum(f.status == stops.RIOT for f in island.facilities)
            row["happiness"] += float(s.get("happiness", 0) or 0)
            for part in ("jobs", "food", "food_quality", "hunger"):
                row[f"happy_{part}"] += float(s.get(f"happiness_part.{part}", 0) or 0)
            row["politics"] += float(s.get("politics.support", 0) or 0)
            row["dark"] += float(s.get("power.short_supply", 0) or 0) >= 0.05
            row["imports"] += float(s.get("trade.imports", 0) or 0)
            row["exports"] += float(s.get("trade.exports", 0) or 0)
            trading += bool((s.get("trade.imports", 0) or 0) + (s.get("trade.exports", 0) or 0))
            if self.scene == "poor":
                self.meals(island, turn, row)
            else:
                self.trade(island, turn, row)
        if self.scene == "stall" and turn > self.join:
            self.out["trading"].append([turn, trading, int(row["islands"])])
        self.out["by_turn"].append([round(row[c], 3) for c in BY_TURN])

    def meals(self, island: Any, turn: int, row: dict[str, float]) -> None:
        planned = planning.is_planned(island, self.defs)
        orders = island.scratch.get(population.FOOD_ORDERS, {})
        for layer, h in sorted(island.economy.households.items()):
            if h.get("persons", 0) < FEW:
                continue
            fed = h.get(population.FED, 1000)
            if turn >= START:
                count = self.out["layers"].setdefault(layer, [0, 0])
                count[0] += 1
                count[1] += fed < 950
            if layer != "jobless":
                continue
            row["jobless"] += h["persons"]
            cost = homes.food_cost(island, self.defs, self.config, h["persons"])
            months = ledger.money(island, household(layer)) / cost if cost else None
            if months is not None:
                row["savings_months"] += months
                row["savings_n"] += 1
            if fed >= 950 or turn < START:
                continue
            got = orders.get(layer)
            if not got:
                why = "none"
            elif got["offered"] < FULL * got["need"]:
                why = "goods"
            else:
                why = "money" if got["ordered"] < FULL * got["need"] else "outbid"
            numbers = [got[k] for k in ("need", "ordered", "offered")] if got else [0, 0, 0]
            months = None if months is None else round(months, 2)
            self.out["hungry"].append(
                [turn, island.id, planned, why, fed, *numbers, months, h["persons"]]
            )

    def trade(self, island: Any, turn: int, row: dict[str, float]) -> None:
        built = [f for f in island.facilities if f.kind == self.kind and f.built]
        working = [f for f in built if f.workers > 0]
        row["traders"] += len(built)
        row["working"] += len(working)
        if turn in (self.join, self.join + 60):
            self.out["traders"].setdefault(str(turn), {})[str(island.id)] = [
                len(working), len(built), planning.is_planned(island, self.defs)
            ]  # fmt: skip
        for f in built:
            loans = banks.loans_by_borrower(island, facility_entity(f.id))
            late = any(x.arrears for x in loans)
            row["arrears"] += late
            if turn > self.join:
                self.out["arrears"] += late
        for entry in island.log:
            args = entry.args or {}
            if entry.kind == "facility_bankrupt" and args.get("facility") == self.kind:
                row["busts"] += 1
                self.out["busts"].append([turn, island.id, [args.get("x"), args.get("y")]])
            elif entry.kind == "trader_refunded":
                row["refunds"] += 1
                self.out["refunds"].append([turn, island.id, [args.get("x"), args.get("y")]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene", choices=sorted(SWITCHES), required=True)
    ap.add_argument("--arm", choices=("off", "on"), required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--islands", type=int, default=24)
    ap.add_argument("--turns", type=int, default=0, help="既定は poor 300、stall は --join ＋ 60")
    ap.add_argument("--join", type=int, default=264, help="stall: 全部の島を圏に入れるターン")
    ap.add_argument("--curve", action="store_true", help="家計の電気の段の注文（LB-47）も入にする")
    a = ap.parse_args()
    turns = a.turns or (300 if a.scene == "poor" else a.join + 60)
    original, box = simulate.load_game, []

    def load_game(path=None):
        game = original(path)
        for key, value in BASE.items():
            if game.config.get(key) != value:
                raise SystemExit(f"土台が違う: {key} = {game.config.get(key)!r}（{value!r} のはず）")
        for name in SWITCHES[a.scene]:
            set_switch(game.config.raw, name, a.arm == "on")
        if a.curve:
            set_switch(game.config.raw, "power.household_curve", True)
        watch = Watch(game, a.scene, a.join)
        watch.out["switches"] = {key: game.config.get(key) for key in BASE}
        box.append(watch)
        run = game.engine.run_turn

        def run_turn(world):
            watch.before(world)
            report = run(world)
            watch.after(world)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(
        ["--scenario", "none", "--islands", str(a.islands), "--seed", str(a.seed)]
        + ["--turns", str(turns), "--gate", "--out", f"{a.name}.json"]
    )
    out = box[0].out | {"seed": a.seed, "arm": a.arm, "islands": a.islands, "turns": turns}
    with open(f"{a.name}.scene.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    print("simulate の戻り値", code, a.scene, a.arm, "種", a.seed)
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{a.name}{x}") for x in (".json", ".scene.json")) else 1


if __name__ == "__main__":
    sys.exit(main())
