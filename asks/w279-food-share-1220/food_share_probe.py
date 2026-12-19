"""家計の層の食料の取り分の余りを次の層へ回す切り替え（household.food_share_pass、LB-49。W-279 の 2 回目）の
切／入の測り。

切 = 前のまま（層の名前の順に献立を組み、食料の取り分は人数の割合だけ）、入 = 1 人あたりの実質の使う額の
高い層から順に献立を組み、人数の割合の取り分のうち頼まなかった量を次の層の取り分に足す。台本が game.yaml の
値を切り替える（版は同じ）。
simulate を --gate --out つきで回し、毎ターン数える:
- 取り分の上限で買えなかった食料: 層ごとに、家計に残る売りの量（人数の割合の取り分を割合で割り戻した量）を
  そのまま上限にしたときに頼む量と、実際の注文の差（増える分だけ）を財ごとに足し、同じ財の 1 回目の板寄せで
  値段以下の売りが売れ残った量との小さいほう（島×ターン×財。層ごとの内わけは差の割合で分ける）。上限に
  する量は切と入で同じ数え方（入は前の層から回ってきた分を除いて割り戻す）
- 層ごとの要る栄養と頼んだ栄養（市場の段の飢えの知らせ household_food）、飢えた層×ターン
- 失業者の層の食料の注文の量に板寄せの値段を掛けた食費と、その栄養
- 飢えで亡くなった人（population.starved）
- 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）

    python food_share_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name fs-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

import hakoniwa_core.modules.market as market_mod
from hakoniwa_core import simulate
from hakoniwa_core.market import auction
from hakoniwa_core.modules.population import FOOD_ORDERS

JOBLESS = "jobless"


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    out = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "household_food": 0,  # 家計の層の食料の注文の量の合計（内部の値。1000 で割ると計算の単位）
        "want": 0,  # 取り分の上限がなければ多く頼んだ量の合計
        "stuck": 0,  # そのうち、同じ財が値段以下で売れ残っていた量
        "stuck_by_layer": {},
        "stuck_by_good": {},
        "stuck_cells": 0,  # stuck が出た島×ターン×財
        "unsold_cheap": 0,  # 食料の 1 回目の板寄せで値段以下の売りが売れ残った量の合計
        "need_by_layer": {},
        "ordered_by_layer": {},
        "short_by_layer": {},  # 要る栄養 − 頼んだ栄養（足りない分だけ）の合計
        "short_turns_by_layer": {},  # 頼んだ栄養が要る栄養に届かなかった層×ターン
        "hungry_turns_by_layer": {},
        "layer_turns": {},
        "jobless_cost": 0,  # 失業者の層の注文の量 × 板寄せの値段（島ごとの通貨の合計。目安）
        "jobless_nutrition": 0,
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    calls: dict[int, list[dict]] = {}
    clears: dict[int, dict[str, dict]] = {}
    cur = {"island": None, "layer": None, "share": 0.0, "first": False, "good": None, "n": 0}
    on = arm == "on"

    original_keep = market_mod.Market._retail_keep

    def retail_keep(island, ctx, layer, *args, **kwargs):
        households = island.economy.households
        total = sum(h["persons"] for h in households.values()) or 1
        cur.update(
            island=island.id, layer=layer, first=True, share=households[layer]["persons"] / total
        )
        return original_keep(island, ctx, layer, *args, **kwargs)

    market_mod.Market._retail_keep = staticmethod(retail_keep)
    original_food = market_mod.food_orders

    def food_orders(need, caps, menu, food_budget, budget):
        plan = original_food(need, caps, menu, food_budget, budget)
        if cur["first"]:
            cur["first"] = False
            calls.setdefault(cur["island"], []).append(
                {
                    "layer": cur["layer"],
                    "share": cur["share"],
                    "need": need,
                    "caps": dict(caps),
                    "plan": {g: q for g, (q, _) in plan.items()},
                    "hungry": False,
                    "args": (menu, food_budget, budget),
                }
            )
        return plan

    market_mod.food_orders = food_orders
    original_hungry = market_mod.hungry_food_orders

    def hungry_food_orders(need, caps, offered, menu, budget, steps, reach=()):
        tiers = original_hungry(need, caps, offered, menu, budget, steps, reach)
        if cur["first"]:
            cur["first"] = False
            basket: dict[str, int] = {}
            for g, q, _ in tiers:
                basket[g] = basket.get(g, 0) + q
            calls.setdefault(cur["island"], []).append(
                {
                    "layer": cur["layer"],
                    "share": cur["share"],
                    "need": need,
                    "caps": dict(caps),
                    "plan": basket,
                    "hungry": True,
                    "args": (dict(offered), menu, budget, steps, reach),
                }
            )
        return tiers

    market_mod.hungry_food_orders = hungry_food_orders
    original_book = market_mod.Market._clear_book

    def clear_book(self, island, ctx, good, *args, **kwargs):
        if ctx.defs.goods[good].get("food"):
            cur.update(good=good, n=0, book_island=island.id)
        try:
            return original_book(self, island, ctx, good, *args, **kwargs)
        finally:
            cur["good"] = None

    market_mod.Market._clear_book = clear_book
    original_clear = auction.clear

    def clear(buys, sells, reference, *args, **kwargs):
        result = original_clear(buys, sells, reference, *args, **kwargs)
        good = cur["good"]
        if good is not None:
            cur["n"] += 1
            if cur["n"] == 1:  # 1 回目の板寄せ（2 回目は売れ残りの値引きのアウトレット）
                cheap = sum(o.quantity for o in sells if auction.sell_limit(o) <= result.price)
                clears.setdefault(cur["book_island"], {})[good] = {
                    "price": result.price,
                    "volume": result.volume,
                    "cheap": cheap,
                }
        return result

    auction.clear = clear

    def add(d: dict, key: str, value) -> None:
        d[key] = d.get(key, 0) + value

    def tally_island(island, defs) -> None:
        rows = calls.get(island.id, [])
        if not rows:
            return
        nutrition = {g: defs.goods[g]["food"]["nutrition"] for g in defs.goods if "food" in defs.goods[g]}
        # 家計に残る売りの量: 人数の割合の取り分（入は前の層から回ってきた分を除く）を割合で割り戻す。
        # 割合の一番大きい層から見積もる（端数の誤差が小さい）
        passed: dict[str, int] = {}
        own: list[dict[str, int]] = []
        for r in rows:
            own.append({g: c - passed.get(g, 0) for g, c in r["caps"].items()})
            if on:
                passed = {g: max(0, c - r["plan"].get(g, 0)) for g, c in r["caps"].items()}
        k = max(range(len(rows)), key=lambda i: rows[i]["share"])
        share = rows[k]["share"]
        if share <= 0:
            return
        left = {g: int(q / share) for g, q in own[k].items()}
        for r in rows:
            for g, c in r["caps"].items():
                left[g] = max(left.get(g, 0), c)
        wants: dict[str, dict[str, int]] = {}
        for r in rows:
            if r["hungry"]:
                offered, menu, budget, steps, reach = r["args"]
                tiers = original_hungry(r["need"], left, offered, menu, budget, steps, reach)
                free: dict[str, int] = {}
                for g, q, _ in tiers:
                    free[g] = free.get(g, 0) + q
            else:
                menu, food_budget, budget = r["args"]
                plan = original_food(r["need"], left, menu, food_budget, budget)
                free = {g: q for g, (q, _) in plan.items()}
            for g, q in free.items():
                more = q - r["plan"].get(g, 0)
                if more > 0:
                    wants.setdefault(g, {})[r["layer"]] = more
            out["household_food"] += sum(r["plan"].values())
        books = clears.get(island.id, {})
        for g, c in books.items():
            unsold = max(0, c["cheap"] - c["volume"])
            out["unsold_cheap"] += unsold
            by_layer = wants.get(g, {})
            want = sum(by_layer.values())
            out["want"] += want
            stuck = min(want, unsold)
            if stuck <= 0:
                continue
            out["stuck"] += stuck
            out["stuck_cells"] += 1
            add(out["stuck_by_good"], g, stuck)
            for layer, more in by_layer.items():
                add(out["stuck_by_layer"], layer, stuck * more / want)
        prices = {g: c["price"] for g, c in books.items()}
        for r in rows:
            layer = r["layer"]
            add(out["layer_turns"], layer, 1)
            if r["hungry"]:
                add(out["hungry_turns_by_layer"], layer, 1)
            if layer == JOBLESS:
                out["jobless_cost"] += sum(q * prices.get(g, 0) for g, q in r["plan"].items())
                out["jobless_nutrition"] += sum(q * nutrition[g] for g, q in r["plan"].items())
        for layer, f in island.scratch.get(FOOD_ORDERS, {}).items():
            need, ordered = f.get("need", 0), f.get("ordered", 0)
            add(out["need_by_layer"], layer, need)
            add(out["ordered_by_layer"], layer, ordered)
            if ordered < need:
                add(out["short_by_layer"], layer, need - ordered)
                add(out["short_turns_by_layer"], layer, 1)

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["household"]["food_share_pass"] = on
        defs = game.defs
        run = game.engine.run_turn

        def run_turn(world):
            calls.clear()
            clears.clear()
            cur.update(island=None, first=False, good=None)
            report = run(world)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                tally_island(island, defs)
                s = island.stats
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(t.population for t in island.tiles)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.food.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, json.dumps(out, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.food.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
