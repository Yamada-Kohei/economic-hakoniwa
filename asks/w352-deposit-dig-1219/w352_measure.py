"""W-352 の直し FX-102（商社の輸入の外貨のこのターンの払い。切り替え fx.import_due_bid）の切／入の測り。

simulate を --gate --out つきで回し（崩れの数え）、毎ターン数えた物を <名前>.w352.json に書く。数える物と
数え方は fx94-fxstop-1203 の台本（asks/fx94-fxstop-1203/fx94_probe.py）と同じ:

- 商社の輸入（圏の段の注文）の、流そうとした分（狙う量の流れる分）・圏の市場に出せた分・外貨で止まった分を、
  決まった値段（最初のターンの前の、島々の財の値段の平均。腕のあいだで同じ）で重みづけた額で足す。
  市場・混合の島と計画経済の島を分ける。指値で重みづけた額も late_limit・all_limit に残す
- 最後のターンの実質 GDP（名目 GDP × 100 ÷ 物価指数の和）と人口、融通の借りと返し、圏の約定の額 ÷ 量

これに W-352 の見張りを足す（判定には使わない）:

- fx_buy: 301 以降、市場・混合の島の商社が為替の段で出した買いの量と、そのターンに増えた持ち高（約定）。
  同じ板で売りも出した商社は数えない
- rate: 301 以降、市場・混合の島（決済通貨を出した島を除く）の決済通貨のレートの 1 ターンの動き（割合）の和と数

    python w352_measure.py --arm off|on --scenario plan --seed 1 --turns 500 --name w352-on-full-plan-s1

arm: off = 切（main と同じ）、on = fx.import_due_bid を入。ほかの設定は版の game.yaml のまま。
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate

LATE = 301


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    if arm not in ("off", "on"):
        print("arm は off か on", file=sys.stderr)
        return 1
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    keys = ("flow", "money", "got", "plan_flow", "plan_got")
    out = {
        "arm": arm,
        "args": rest,
        "late": dict.fromkeys(keys, 0),
        "all": dict.fromkeys(keys, 0),
        "late_limit": {"flow": 0, "money": 0, "got": 0},
        "all_limit": {"flow": 0, "money": 0, "got": 0},
        "at_quota_late": 0,
        "market_island_turns_late": 0,
        "debt_last": 0,
        "price_mid": [0, 0],
        "price_late": [0, 0],
        "real_gdp": 0.0,
        "population": 0,
        "drawn": {"all": 0, "late": 0},
        "repaid": {"all": 0, "late": 0},
        "fx_buy": {"asked": 0, "filled": 0, "rows": 0, "full": 0},
        "rate": {"sum": 0.0, "n": 0},
    }
    turn_box = {"t": 0}
    weights: dict[str, int] = {}
    last_rates: dict[tuple[int, int], int] = {}

    def load_game(path=None):
        game = original(path)
        game.config.raw["fx"]["import_due_bid"] = arm == "on"
        from hakoniwa_core.economy import entity_of
        from hakoniwa_core.modules import trade as trade_mod
        from hakoniwa_core.trade import fx as fx_mod
        from hakoniwa_core.trade import money as fxmoney
        from hakoniwa_core.trade import swap as swap_mod
        from hakoniwa_core.trade import traders, traders_of
        from hakoniwa_core.units import QUANTITY_SCALE

        lend, pay_back = swap_mod._lend, swap_mod._pay_back

        def lend_counted(world, lender, borrower, currency, amount):
            for k in ("all", "late") if turn_box["t"] >= LATE else ("all",):
                out["drawn"][k] += amount
            lend(world, lender, borrower, currency, amount)

        def pay_back_counted(world, island, lender, currency, amount):
            for k in ("all", "late") if turn_box["t"] >= LATE else ("all",):
                out["repaid"][k] += amount
            pay_back(world, island, lender, currency, amount)

        swap_mod._lend, swap_mod._pay_back = lend_counted, pay_back_counted

        clear = fx_mod.clear

        def clear_counted(world, island, currency, book, width):
            if turn_box["t"] < LATE or traders.is_planned(island):
                return clear(world, island, currency, book, width)
            mine = {entity_of(game.config, f) for f in traders_of(island, game.config)}
            asked: dict[str, int] = {}
            for o, who, _ in book.buys:
                if who in mine:
                    asked[who] = asked.get(who, 0) + o.quantity
            selling = {who for _, who, _ in book.sells}
            before = {who: fxmoney.holding(island, who, currency) for who in asked}
            result = clear(world, island, currency, book, width)
            box = out["fx_buy"]
            for who, qty in asked.items():
                if who in selling or qty <= 0:
                    continue
                got = max(0, fxmoney.holding(island, who, currency) - before[who])
                box["asked"] += qty
                box["filled"] += min(got, qty)
                box["rows"] += 1
                box["full"] += got >= qty
            return result

        fx_mod.clear = clear_counted

        rnd = trade_mod._Round
        orig = rnd._import_order

        def import_order(self, island, f, entity, item, good, bloc, left, money_left):
            planned = traders.is_planned(island)
            want = traders.import_want(game.config, item, planned)
            order = orig(self, island, f, entity, item, good, bloc, left, money_left)
            terms, _ = self._import_terms(island, good, bloc)
            flow = min(want, item.get("m", 0))
            if terms is None or flow <= 0:
                return order
            got = min(order.quantity if order is not None else 0, flow)
            z = weights.get(good, 0)
            lim = terms.limit
            for part_ in ["all", "late"] if turn_box["t"] >= LATE else ["all"]:
                if not planned:
                    raw = out[part_ + "_limit"]
                    raw["flow"] += lim * flow // QUANTITY_SCALE
                    raw["got"] += lim * got // QUANTITY_SCALE
                    if item.get("why") == "money":
                        raw["money"] += lim * (flow - got) // QUANTITY_SCALE
                box = out[part_]
                if planned:
                    box["plan_flow"] += z * flow // QUANTITY_SCALE
                    box["plan_got"] += z * got // QUANTITY_SCALE
                else:
                    box["flow"] += z * flow // QUANTITY_SCALE
                    box["got"] += z * got // QUANTITY_SCALE
                    if item.get("why") == "money":
                        box["money"] += z * (flow - got) // QUANTITY_SCALE
            return order

        rnd._import_order = import_order
        run = game.engine.run_turn

        def run_turn(world):
            if not weights:  # 決まった値段: 最初のターンの前の、島々の財の値段の平均（腕のあいだで同じ）
                sums = {}
                for island in world.islands.values():
                    if island.has_economy:
                        for g, p in island.economy.prices.items():
                            if p > 0:
                                sums.setdefault(g, []).append(p)
                weights.update({g: sum(v) // len(v) for g, v in sums.items()})
                out["weights"] = dict(weights)
            turn_box["t"] = world.turn + 1
            report = run(world)
            _count(world, game.config, traders)
            return report

        game.engine.run_turn = run_turn
        return game

    def _count(world, config, traders):
        from hakoniwa_core.trade import blocs, swap
        from hakoniwa_core.trade import fx as fx_mod

        t = world.turn
        all_blocs = blocs.blocs(world)
        issuers = {b["currency"] for b in all_blocs}
        if all_blocs and t > 150:
            value = volume = 0
            for b in all_blocs:
                for good, qty in b.get("volume", {}).items():
                    price = b.get("prices", {}).get(good, 0)
                    value += price * qty
                    volume += qty
            box = out["price_late"] if t >= LATE else out["price_mid"]
            box[0] += value
            box[1] += volume
        gdp = pop = 0.0
        debt = 0
        for _, island in sorted(world.islands.items()):
            if not island.has_economy:
                continue
            s = island.stats
            market = not traders.is_planned(island) and island.id not in issuers
            if market:
                debt += swap.debt_value(island)
                if t >= LATE:
                    out["market_island_turns_late"] += 1
                    room = swap.quota_room(island, config)
                    if room is not None and room <= 0:
                        out["at_quota_late"] += 1
                for b in all_blocs:
                    if island.id not in b["members"]:
                        continue
                    key = (island.id, b["currency"])
                    now = fx_mod.rates(island).get(str(b["currency"]))
                    if now is None:
                        continue
                    before = last_rates.get(key)
                    if t >= LATE and before:
                        out["rate"]["sum"] += (now - before) / before
                        out["rate"]["n"] += 1
                    last_rates[key] = now
            cpi = float(s.get("cpi", 0) or 0)
            if cpi:
                gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
            pop += sum(tile.population for tile in island.tiles)
        out["debt_last"] = debt
        out["real_gdp"], out["population"] = gdp, int(pop)

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.w352.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.w352.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
