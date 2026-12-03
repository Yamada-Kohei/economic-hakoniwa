"""外貨の止まりの直し 2 回目（FX-92 融通の借りの再編 + FX-93 中央銀行の売りを民間の買いまで）の測り
（W-273・W-62・C8）。

simulate を --gate --out つきで回し（崩れの数え）、毎ターン数えた物を <名前>.fx92.json に書く（数える物は
fx92-relief-1203 と同じ）:
- 市場・混合の島の商社の輸入の 1 ターンに流す分（決済通貨、指値）と、外貨（money）で止まった分、
  届いた分。301 ターン以降と全体。計画経済の島の届いた分
- 融通の枠いっぱいの市場の島×ターン（301 以降）、最後のターンの市場の島の融通の借り
- 圏の約定の額 ÷ 約定の量（151〜300 と 301 以降）、帳消しの累計、最後の実質 GDP と人口
- 見張り: 新しく借りた額・返した額、帳消しの回数と 2 回以上受けた島、帳消しの 1 年後の借り、
  消せなかった額、貸し手ごとの損の偏り

    python fx93_probe.py --arm off|on|r92|d93 --scenario plan --seed 1 --turns 500 --name fx93-on-full-plan-s1

arm: off = 両方切、on = 両方入（FX-92 は既定の形: 毎年・1.5 倍・3 年は次の帳消しなし）、
r92 = FX-92 だけ、d93 = FX-93 だけ。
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
        "at_quota_late": 0,
        "market_island_turns_late": 0,
        "debt_last": 0,
        "price_mid": [0, 0],
        "price_late": [0, 0],
        "relieved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "drawn": {"all": 0, "late": 0},
        "repaid": {"all": 0, "late": 0},
        "relief_events": 0,
        "relief_events_late": 0,
        "relieved_twice_islands": 0,
        "rebound": [0, 0],
        "lapsed": 0,
        "lender_top_share": 0.0,
        "lender_planned_share": 0.0,
    }
    times: dict[int, int] = {}
    seen: dict[int, int] = {}
    pending: dict[int, int] = {}
    turn_box = {"t": 0}

    def load_game(path=None):
        game = original(path)
        rule = game.config.raw["fx"]["swap_relief"]
        rule["enabled"] = arm in ("on", "r92")
        game.config.raw["fx"]["dealer_meets_demand"] = arm in ("on", "d93")
        from hakoniwa_core.trade import swap as swap_mod

        relieve, lend, pay_back = swap_mod.relieve, swap_mod._lend, swap_mod._pay_back

        def relieve_once(world, config):
            relieve(world, config)

        def lend_counted(world, lender, borrower, currency, amount):
            for k in ("all", "late") if turn_box["t"] >= LATE else ("all",):
                out["drawn"][k] += amount
            lend(world, lender, borrower, currency, amount)

        def pay_back_counted(world, island, lender, currency, amount):
            for k in ("all", "late") if turn_box["t"] >= LATE else ("all",):
                out["repaid"][k] += amount
            pay_back(world, island, lender, currency, amount)

        swap_mod.relieve, swap_mod._lend, swap_mod._pay_back = relieve_once, lend_counted, pay_back_counted
        from hakoniwa_core.modules import trade as trade_mod
        from hakoniwa_core.trade import traders
        from hakoniwa_core.units import QUANTITY_SCALE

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
            z = terms.limit
            for part_ in (["all", "late"] if turn_box["t"] >= LATE else ["all"]):
                box = out[part_]
                if planned:
                    box["plan_flow"] += z * flow // QUANTITY_SCALE
                    box["plan_got"] += z * got // QUANTITY_SCALE
                else:
                    if part_ == "late":
                        b = out.setdefault("by", {}).setdefault(f"{island.id}:{good}", [0, 0, 0, 0, 0])
                        b[0] += z * flow // QUANTITY_SCALE
                        b[1] += z * (flow - got) // QUANTITY_SCALE if item.get("why") == "money" else 0
                        b[2] += flow
                        b[3] = max(b[3], z)
                        b[4] += 1
                    box["flow"] += z * flow // QUANTITY_SCALE
                    box["got"] += z * got // QUANTITY_SCALE
                    if item.get("why") == "money":
                        box["money"] += z * (flow - got) // QUANTITY_SCALE
            return order

        rnd._import_order = import_order
        run = game.engine.run_turn

        def run_turn(world):
            turn_box["t"] = world.turn + 1
            report = run(world)
            _count(world, game.config, traders)
            return report

        game.engine.run_turn = run_turn
        return game

    def _count(world, config, traders):
        from hakoniwa_core.trade import blocs, swap

        t = world.turn
        all_blocs = blocs.blocs(world)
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
        debt = relieved = 0
        for _, island in sorted(world.islands.items()):
            if not island.has_economy:
                continue
            s = island.stats
            relieved += swap.relieved_value(island, as_lender=True)
            if not traders.is_planned(island) and island.id not in {b["currency"] for b in all_blocs}:
                debt += swap.debt_value(island)
                if t >= LATE:
                    out["market_island_turns_late"] += 1
                    room = swap.quota_room(island, config)
                    if room is not None and room <= 0:
                        out["at_quota_late"] += 1
            cpi = float(s.get("cpi", 0) or 0)
            if cpi:
                gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
            pop += sum(tile.population for tile in island.tiles)
        out["debt_last"] = debt
        out["relieved"] = relieved
        if t % 12 == 0:
            for i, island in sorted(world.islands.items()):
                if not island.has_economy:
                    continue
                got = swap.relieved_value(island, as_lender=False)
                now = swap.debt_value(island)
                if i in pending:
                    out["rebound"][0] += pending.pop(i)
                    out["rebound"][1] += now
                if got > seen.get(i, 0):
                    seen[i] = got
                    times[i] = times.get(i, 0) + 1
                    out["relief_events"] += 1
                    out["relief_events_late"] += t >= LATE
                    pending[i] = now
            out["relieved_twice_islands"] = sum(1 for n in times.values() if n >= 2)
            losses = {
                i: swap.relieved_value(island, as_lender=True)
                for i, island in world.islands.items()
                if island.has_economy
            }
            total = sum(losses.values())
            if total > 0:
                out["lender_top_share"] = max(losses.values()) / total
                out["lender_planned_share"] = (
                    sum(v for i, v in losses.items() if traders.is_planned(world.islands[i])) / total
                )
            out["lapsed"] = sum(
                v
                for island in world.islands.values()
                for row in swap.island_state(island).get(swap.RELIEF_LAPSED, {}).values()
                for v in row.values()
            )
        out["real_gdp"], out["population"] = gdp, int(pop)

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.fx92.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    print("simulate の戻り値", code)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.fx92.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
