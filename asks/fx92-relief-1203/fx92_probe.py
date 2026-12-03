"""融通の借りの再編（FX-92、fx.swap_relief。既定は切）の切／入の測り（W-62・C8、W-273 の続き）。

simulate を --gate --out つきで回し（崩れの数え）、毎ターン数えた物を <名前>.fx92.json に書く:
- 市場・混合の島の商社の輸入の 1 ターンに流す分（決済通貨、指値）と、外貨（money）で止まった分、
  届いた分（注文に出た分）。301 ターン以降と全体
- 計画経済の島の商社の輸入の届いた分（同じ数え方。貸し手の側が悪くならないか）
- 融通の枠いっぱいの市場の島×ターン（301 ターン以降）、最後のターンの市場の島の融通の借り
- 圏の約定の額 ÷ 約定の量（決済通貨。151〜300 と 301 以降。W-299 の 3 節の値段の下がり）
- 帳消しの累計（貸し手側）、最後のターンの実質 GDP（GDP ÷ 物価指数）と人口
- 悪用と効き目の見張り: 新しく借りた額・返した額（融通、通貨の額、301 以降と全体）、帳消しの回数
  （島×年）と 2 回以上受けた島の数、帳消しの 1 年後に借りが戻った割合（1 年後の借り ÷ 帳消し直後の
  借り）、消せなかった額、貸し手ごとの損の偏り（一番大きい貸し手の割合、計画経済の島の割合）

    python fx92_probe.py --arm off|on|guard --scenario plan --seed 1 --turns 500 --name fx92-on-full-plan-s1

arm: off = 切、on = 毎年で歯止めなし（guard_years 0）、guard = 毎年で歯止めあり（既定の 3 年・半分）、
once = ターン 312 の 1 度だけ（歯止めなし。HIPC の 1 度きりの形）。
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate

LATE = 301
ONCE = 312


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
        rule["enabled"] = arm in ("on", "guard")
        if arm in ("on", "once"):
            rule["guard_years"] = 0
        from hakoniwa_core.trade import swap as swap_mod

        relieve, lend, pay_back = swap_mod.relieve, swap_mod._lend, swap_mod._pay_back

        def relieve_once(world, config):
            if arm == "once":
                rule["enabled"] = world.turn == ONCE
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
