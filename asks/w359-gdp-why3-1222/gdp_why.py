"""w359-landed-ask3-1222 の台本の入口: landed_probe.py をそのまま動かし、GDP に入った在庫の増減を品と施設の種類
ごとに書き出す数えだけを足す（参考。世界は変えない）。1 回目の測りでは、実質 GDP の線が落ちたわけを記録から
確かめられなかったので、初めから残しておく。

- 出力 <名前>.gdpwhy.json: 毎ターンの世界の合計（実質 GDP・実質の産出・在庫の増減の品ごとの上位）、島ごとの細い行、
  輸送船の在庫の増減が大きかった島×ターンの内訳。「買った値段との差」は、商社の荷を買った値段で数えた分（FX-106）と
  島の値段で数えた分の差

    python gdp_why.py --arm off|on --scenario plan --seed 1 --turns 500 --name w359c-on-full-plan-s1

確かめの回しだけで使う引数: --watch 41（この島の統計を 270 ターン目から全部書く）、--cap-from 295（このターンの
終わりに、輸送船の値段の上げ止め FX-110 を入にする）
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

# 受付は台本の置き場を読み込みの道に入れないので、隣の landed_probe.py を読めるようにする
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import landed_probe  # noqa: E402

from hakoniwa_core import gate, simulate  # noqa: E402
from hakoniwa_core.economy import books  # noqa: E402
from hakoniwa_core.economy.prices import initial_prices  # noqa: E402
from hakoniwa_core.units import QUANTITY_SCALE, money_of  # noqa: E402

SHIP = "transport_ship"
SINCE = 61  # 契約の場面を足した次のターンから書く
BIG = 500_000_000  # 物価で割った額がこれ（5 億）以上の、輸送船の在庫の増減を内訳つきで書く
TOP = 6  # 世界の合計で書く品の数
COST = "買った値段との差"
WATCH_SINCE = 270  # --watch の島の統計を書き始めるターン
CAP = "trade.foreign_carrier.caps_ship_price"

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
        # 商社の荷は、決算の段が買った値段の増減に置き換える（FX-106）。島の値段で数えた分との差を 1 つの行にする
        values[COST] = sum(island.scratch.get("inventory_changes", {}).values()) - sum(values.values())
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


def watch(world, ids: list[int], out: dict[str, Any]) -> None:
    """選んだ島の統計を、そのまま全部書く（{島: {統計の名前: {ターン: 値}}}）。"""
    if world.turn < WATCH_SINCE:
        return
    for i in ids:
        rows = out.setdefault("watch", {}).setdefault(i, {})
        for key, value in world.islands[i].stats.items():
            value = round(value, 4) if isinstance(value, float) else value
            rows.setdefault(key, {})[world.turn] = value


def main(argv: list[str]) -> int:
    ids, argv = landed_probe.take(argv, "--watch")
    cap_from, argv = landed_probe.take(argv, "--cap-from")
    watched = [int(x) for x in ids.split(",")] if ids else []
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
                if cap_from and world.turn == int(cap_from):
                    landed_probe.set_switch(game.config.raw, CAP, True)
                    out["cap_from"] = world.turn
                report = turn(world, *args, **kwargs)
                record(world, game, out, prices0)
                watch(world, watched, out)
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
