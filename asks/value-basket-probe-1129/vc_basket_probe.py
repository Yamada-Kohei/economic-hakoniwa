"""価値の創造「先に測る」の追加計測の probe（掲示板 #6986・#6989、会議（小）: 価値の創造の
締め #6814・#6818、籠の改訂 #6841・#6844）。

先行の集計（軽い仕事その8、#6984）で、1200 ターンの既存記録には会議の物差しの列が
無いことが分かった。ここでは、ゲームの計算と core は変えず、この台本がターンごとに
状態を読んで、次の列を書き出す:

  income.<層>: 層ごとの家計の可処分所得（そのターン。households[層]["income"] の最後）
  persons.<層>: 層の人数
  price.<財>: 主な財（consumer の財と籠の財）のそのターンの市場の値段（約定・気配・
    持ち越しの別は markets の記録どおり。記録が無い財は島の値段表から）
  kind.<施設の種類>.working: 産業ごとに働く人の数（measure.jobs と同じ数え方）
  籠（食料・衣料・住まい・燃料）の必要量と実際に買えた量:
    food_need: 食料の要る量（栄養、1000 分の 1。population.food_need と同じ式を
      状態から読んで計算。自給の人の分は除く）
    food_bought: 家計が買えた食料の栄養（約定の記録から、財ごとの栄養を掛けた合計）
    food_spent: 家計の食料への支出（約定の代金の合計）
    food_by_good: 財ごとの買えた量（代わりの品の購入の読み用）
    cloth_need: 衣料の要る量（needs.clothes_wanted の「目安まで全部埋める量」の合計）
    cloth_bought / cloth_spent: 家計が買えた衣料の量と支出
    fuel_need: 燃料の要る量（needs.car_fuel（持っている自動車の分）の合計）
    fuel_bought / fuel_spent: 家計が買えた燃料の量と支出
    housing_want / housing_space: 住まいの望む広さと実際の広さ（1 人あたり、stats）
    housing_spent: 家計の住まいへの支出（帳簿の家計の housing。そのターンの島の合計）
  cpi: そのターンの物価指数（stats。発散の洗い出し用）
  planned: 計画経済の島か（economy/plan.is_planned）

終わりに <out>.gate.json（崩れの gate.Recorder の数と明細）を書く。

使い方:
    python3 -X utf8 vc_basket_probe.py probe --scenario plan --seed 1 \
        --turns 1200 --out vc-plan-s1.jsonl.gz
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from collections import Counter
from pathlib import Path

SCENARIOS = ("plan", "independent")


def _open(path: str, mode: str):
    if path.endswith(".gz"):
        return gzip.open(path, mode, encoding="utf-8")
    return open(path, mode, encoding="utf-8")


def _round(value: float, digits: int = 4):
    return round(float(value), digits)


def probe(args: argparse.Namespace) -> int:
    from hakoniwa_core import facilities as fac
    from hakoniwa_core import measure
    from hakoniwa_core.economy import books, needs
    from hakoniwa_core.economy import plan as planning
    from hakoniwa_core.game import load_game
    from hakoniwa_core.gate import Recorder
    from hakoniwa_core.modules.population import subsistence_persons
    from hakoniwa_core.state.generate import generate_world
    from hakoniwa_core.units import to_milli

    game = load_game(None)
    defs, config = game.defs, game.config
    scenario = measure.SCENARIOS[args.scenario]
    world = generate_world(args.seed, scenario.islands, config, defs)
    recorder = Recorder(world, defs, config)

    foods = sorted(g for g, d in defs.goods.items() if "food" in d)
    nutrition = {g: defs.goods[g]["food"]["nutrition"] for g in foods}
    clothing = needs.clothing_goods(defs, config)
    fuel_goods = sorted(config.get("household.cars.fuel"))
    # 主な財の値段: 家計が買う財（consumer）と籠の財
    price_goods = sorted(
        {g for g, d in defs.goods.items() if d.get("consumer")} | set(foods) | set(clothing) | set(fuel_goods)
    )
    per_person = config.get("population.food_per_person")

    with _open(args.out, "wt") as out:
        for _ in range(args.turns):
            measure.queue_scenario_orders(world, scenario, defs, config)
            game.engine.run_turn(world)
            recorder.record(world)
            for iid, island in sorted(world.islands.items()):
                if not island.has_economy:
                    continue
                s = island.stats
                hh = island.economy.households
                row: dict = {
                    "turn": world.turn,
                    "island": iid,
                    "planned": int(planning.is_planned(island, defs)),
                    "population": s.get("population", 0),
                    "cpi": s.get("cpi"),
                }
                # 層ごとの所得と人数
                for layer in sorted(hh):
                    h = hh[layer]
                    row[f"persons.{layer}"] = h["persons"]
                    row[f"income.{layer}"] = h["income"][-1] if h.get("income") else 0
                # 主な財の値段（市場の記録を優先し、無ければ島の値段表）
                market_price = {r.good: r.price for r in island.markets}
                for g in price_goods:
                    price = market_price.get(g, island.economy.prices.get(g))
                    if price is not None:
                        row[f"price.{g}"] = price
                # 産業ごとに働く人の数
                for key, value in measure.jobs(island, defs, config).items():
                    if key.startswith("kind.") and key.endswith(".working") and value:
                        row[key] = _round(value, 2)
                # 家計の約定（買えた量と支出）
                bought: Counter = Counter()
                spent: Counter = Counter()
                for t in island.trades:
                    if t.buyer.startswith("hh:"):
                        bought[t.good] += t.quantity
                        spent[t.good] += t.amount
                # 食料: 要る量（自給の人を除いた人数 × 1 人あたり。food_need と同じ式）
                share = fac.labor_share(defs, island)
                persons_net = sum(
                    t.population - subsistence_persons(defs, island, t, share)
                    for t in island.tiles
                    if t.population
                )
                row["food_need"] = to_milli(persons_net * per_person)
                row["food_bought"] = _round(
                    sum(bought[g] * nutrition[g] for g in foods), 1
                )
                row["food_spent"] = sum(spent[g] for g in foods)
                row["food_by_good"] = {g: bought[g] for g in foods if bought[g]}
                # 衣料: 要る量は「目安まで全部埋める量（傷む分を含む）」の合計。
                # あわせて、持っている量と目安（在庫のそろい具合の判定用）も残す
                row["cloth_need"] = sum(
                    needs.clothes_wanted(config, h, g)[1] for h in hh.values() for g in clothing
                )
                row["cloth_bought"] = sum(bought[g] for g in clothing)
                row["cloth_spent"] = sum(spent[g] for g in clothing)
                row["cloth_held"] = sum(
                    needs.clothes_held(config, h, g) for h in hh.values() for g in clothing
                )
                row["cloth_target"] = sum(
                    to_milli(h["persons"] * needs.target_of(config, g))
                    for h in hh.values()
                    for g in clothing
                )
                # 燃料: 要る量は持っている自動車の分
                fuel_need: Counter = Counter()
                for layer in hh:
                    for g, q in needs.car_fuel(config, needs.cars_owned(island, layer)).items():
                        fuel_need[g] += q
                row["fuel_need"] = sum(fuel_need.values())
                row["fuel_bought"] = sum(bought[g] for g in fuel_goods)
                row["fuel_spent"] = sum(spent[g] for g in fuel_goods)
                # 住まい: 望む広さと実際の広さ（1 人あたり）と、家計の支出
                row["housing_want"] = s.get("housing.want")
                row["housing_space"] = s.get("housing.space")
                row["housing_spent"] = books.sector(island, books.HOUSEHOLDS).get("housing", 0)
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
    gate_path = args.out.removesuffix(".gz").removesuffix(".jsonl") + ".gate.json"
    with open(gate_path, "w", encoding="utf-8") as fh:
        json.dump(
            {"counts": recorder.collapse_counts(), "found": recorder.collapses()},
            fh,
            ensure_ascii=False,
            indent=1,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--scenario", choices=SCENARIOS, required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--turns", type=int, default=1200)
    p.add_argument("--out", required=True)
    p.set_defaults(func=probe)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
