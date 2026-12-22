"""w359-gdp-why-1222（記録だけ）: w359-landed-ask2-1222 の plan 種 4 の 2 本（切・入）を、同じ世界のままもう一度
回して、GDP に入った在庫の増減を品と施設の種類ごとに書き出す。

わけ: その測りは線 6 本のうち実質 GDP だけが不合格（0.9751 倍、線は 0.98 以上）で、減りの約 6 割が plan 種 4 の 1 組
だった。切の側の 1 つの島で輸送船の値段が初めの 784 倍まで上がり、そのターンの世界の名目 GDP が 5 倍に跳ねている。船の
荷を島のその月の値段で在庫に数えた分とみているが、測りの記録には品ごとの内訳が無いので、ここで確かめる。

- 台本 landed_probe.py（w359-landed-ask2-1222 の物を一字も変えない）をそのまま動かし、数えだけを足す。世界は変えない
  （出力の digest が測りの 2 本と同じになる）
- 出力 <名前>.gdpwhy.json: 毎ターンの世界の合計（実質 GDP・実質の産出・在庫の増減の品ごとの上位）、島ごとの細い行、
  輸送船の在庫の増減が大きかった島×ターンの内訳（施設の種類・GDP の生産の側と支出の側）

    python gdp_why.py --arm off --scenario plan --seed 4 --turns 500 --name w359w-off-full-plan-s4
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import landed_probe

from hakoniwa_core import gate, simulate
from hakoniwa_core.economy import books
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.units import QUANTITY_SCALE, money_of

SHIP = "transport_ship"
SINCE = 61  # 契約の場面を足した次のターンから書く
BIG = 500_000_000  # 物価で割った額がこれ（5 億）以上の、輸送船の在庫の増減を内訳つきで書く
TOP = 6  # 世界の合計で書く品の数

parts: dict[int, dict[str, dict[str, list[int]]]] = {}  # 島 → 品 → 施設の種類 → [量, その月の値段での値打ち]


def install() -> None:
    """GDP に入る在庫の増減（決算の段の books.inventory_changes）を、品と施設の種類ごとに写す。"""
    original = books.inventory_changes

    def inventory_changes(island, prices):
        kinds = {f.id: f.kind for f in island.facilities}
        out: dict[str, dict[str, list[int]]] = {}
        for facility, goods in books.stock_flows(island).items():
            for good, qty in goods.items():
                row = out.setdefault(good, {}).setdefault(kinds.get(facility, "なくなった施設"), [0, 0])
                row[0] += qty
                row[1] += money_of(prices.get(good, 0), qty)
        parts[island.id] = out
        return original(island, prices)

    books.inventory_changes = inventory_changes


def record(world, game, out: dict[str, Any], prices0: dict[int, dict]) -> None:
    turn = world.turn
    if turn < SINCE:
        return
    real = output = inventory = 0.0
    goods: dict[str, float] = {}
    rows = []
    for island in world.islands.values():
        if not island.has_economy:
            continue
        s = island.stats
        cpi = float(s.get("cpi", 0) or 0)
        if not cpi:
            continue
        if island.id not in prices0:
            prices0[island.id] = initial_prices(game.defs, game.config, island.resources)
        first = prices0[island.id]
        gdp = float(s.get("gdp", 0) or 0)
        mine = parts.get(island.id, {})
        values = {g: sum(v for _, v in kinds.values()) for g, kinds in mine.items()}
        total = sum(values.values())
        out["gap"] = max(out["gap"], abs(total - s.get("gdp.spend.inventory", 0)))  # 0 なら数えもれが無い
        ship = mine.get(SHIP, {})
        moved = sum(q for q, _ in ship.values())
        ratio = island.economy.prices.get(SHIP, 0) / first[SHIP] if first.get(SHIP) else 0.0
        real += gdp * 100 / cpi
        output += gate.real_output(s, first)
        inventory += total * 100 / cpi
        for good, value in values.items():
            goods[good] = goods.get(good, 0.0) + value * 100 / cpi
        # 島の細い行: 島・名目 GDP・物価・在庫の増減・輸送船の分（百万）・動いた輸送船（千分の 1 隻）・船の値段の倍率
        rows.append(
            [island.id, round(gdp / 1e6), round(cpi, 1), round(total / 1e6)]
            + [round(values.get(SHIP, 0) / 1e6), round(moved * 1000 / QUANTITY_SCALE), round(ratio, 2)]
        )
        if abs(values.get(SHIP, 0)) * 100 / cpi >= BIG:
            out["ships"].append(
                {
                    "t": turn,
                    "island": island.id,
                    "ratio": round(ratio, 2),
                    "gdp": round(gdp),
                    "cpi": round(cpi, 2),
                    "kinds": {k: [round(q * 1000 / QUANTITY_SCALE), v] for k, (q, v) in ship.items()},
                    "prod": {k[9:]: v for k, v in s.items() if k.startswith("gdp.prod.") and v},
                    "spend": {k[10:]: v for k, v in s.items() if k.startswith("gdp.spend.") and v},
                }
            )
    top = sorted(goods.items(), key=lambda x: -abs(x[1]))[:TOP]
    out["world"].append(
        [turn, round(real / 1e6), round(output / 1e6), round(inventory / 1e6)]
        + [round(goods.get(SHIP, 0.0) / 1e6), {g: round(v / 1e6) for g, v in top}]
    )
    out["islands"].append([turn, rows])


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    install()
    out: dict[str, Any] = {"gap": 0, "world": [], "ships": [], "islands": []}
    prices0: dict[int, dict] = {}
    start = simulate.main

    def run(rest):  # landed_probe が load_game を差し替えた後で、その外側にもう 1 枚かぶせる
        inner = simulate.load_game

        def load_game(*a, **k):
            game = inner(*a, **k)
            turn = game.engine.run_turn

            def run_turn(world, *args, **kwargs):
                report = turn(world, *args, **kwargs)
                record(world, game, out, prices0)
                return report

            game.engine.run_turn = run_turn
            return game

        simulate.load_game = load_game
        return start(rest)

    simulate.main = run
    code = landed_probe.main(argv)
    with open(f"{name}.gdpwhy.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return code if os.path.exists(f"{name}.gdpwhy.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
