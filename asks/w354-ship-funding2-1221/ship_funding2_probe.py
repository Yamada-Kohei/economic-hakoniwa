"""船の前注文の資金繰りの切り替え（trade.order_funding、FX-103。W-354）の 2 版の測り（w354-ship-funding2-1221）。

1 回目の測り w354-ship-funding-1220 の台本 ship_funding_probe.py と同じ数え方に、買い手の不履行の取り消しの
買い手が民営か国営か（取り消しのときの買い手の持ち主。買い手が消えていたら、注文したときの持ち主）を足した
（ネオンの見直し #9569「残った不履行に国営が入っているか」）。

切 = 前のまま（注文のときは手付けが払えるかだけを見て、建造の間と引き渡しの払いは運転資金か持ち主の出資で
賄う。作り上げたのに払えずに取り消しても、足りない船の記録は残る）、入 = 民営の海運業は代金の全額を手元の
余りと持ち主の出せるお金で払える隻数だけ注文し、船の代金は運転資金で借りずに持ち主が出す。どの海運業も、
払えずに取り消したら足りない船の記録を数え直し、届く見込みに造船所の手元の船を数える。台本が game.yaml の
値を切り替える（版は同じ）。
simulate を --gate --out つきで回し、毎ターン数える:
- 船の前注文: 出した注文と隻数（民営・国営の海運業ごと）、引き渡し、買い手の不履行の取り消し（そのとき
  払っていた額の代金に対する割合）、造船所の遅れの取り消し
- 足りない船があり島に造船所があるのに注文しなかった（払えない）ターン（民営・国営ごと）
- 海運業の差し押さえ（倒産。民営・国営ごと）、海運業に貸した運転資金（件数と額）、持ち主の出資の額
- 船が足りずに荷を残した島×ターン、港があるのに海運業がない（差し押さえの間を含まない）島×ターン、
  船団の隻数（ターンの平均と最後）
- 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）

    python ship_funding2_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name sf2-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import SEIZED, banks, facility_entity
from hakoniwa_core.modules import banking as banking_mod
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.trade import orders, port_of, shipping_of, ships, started
from hakoniwa_core.units import money_of

MILLI = 1000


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
        "orders_private": 0,
        "orders_state": 0,
        "ordered_ships": 0.0,
        "delivered_ships": 0.0,
        "defaulted": 0,
        "defaulted_ships": 0.0,
        "defaulted_paid_share": 0.0,  # 不履行の取り消しで返らなかった額 ÷ 代金 の合計（件の平均は ÷ defaulted）
        "defaulted_private": 0,  # 不履行の取り消しの買い手が民営（2 版で足した）
        "defaulted_state": 0,  # 同じく国営
        "defaulted_unknown": 0,  # 買い手が消えていて、注文したときの持ち主も分からない
        "defaulted_gone": 0,  # 取り消しのときに買い手の施設が無かった（倒産の後の取り壊しなど）
        "late_cancelled": 0,
        "refused_private_turns": 0,
        "refused_state_turns": 0,
        "seized_private": 0,
        "seized_state": 0,
        "working_loans": 0,
        "working_lent": 0,
        "owner_injected": 0,
        "ship_short_turns": 0,
        "no_shipping_turns": 0,
        "fleet_sum": 0.0,
        "fleet_end": 0.0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "events": [],  # 注文・不履行・差し押さえの記録（はじめの 300 件）
    }
    seized_before: set[tuple[int, int]] = set()
    gdp_history: list[float] = []
    state = {"turn": 0}

    def note(kind, **args):
        if len(out["events"]) < 300:
            out["events"].append({"kind": kind, "turn": state["turn"], **args})

    original_place = orders.place
    placed_by: dict[tuple[int, int], bool] = {}  # (島, 施設) → 注文したときに民営だったか

    def place(island, defs, config, f, turn):
        want = orders.order_wanted(island, config, f, turn) if orders.yards(island, defs, config) else 0
        qty = original_place(island, defs, config, f, turn)
        private = f.owner == OWNER_PRIVATE
        if qty > 0:
            placed_by[(island.id, f.id)] = private
            out["orders_private" if private else "orders_state"] += 1
            out["ordered_ships"] += qty / MILLI
            note("order", island=island.id, private=private, ships=qty / MILLI)
        elif qty == 0 and want > 0:
            out["refused_private_turns" if private else "refused_state_turns"] += 1
        return qty

    orders.place = place
    original_cancel = orders._cancel

    def cancel(island, config, yard, o, refund, claims=None):
        if refund:
            out["late_cancelled"] += 1
        else:
            value = money_of(o["price"], o["qty"])
            out["defaulted"] += 1
            out["defaulted_ships"] += o["qty"] / MILLI
            share = o["paid"] / value if value > 0 else 0.0
            out["defaulted_paid_share"] += share
            buyer = island.facility(o["buyer"])
            if buyer is not None:
                private = buyer.owner == OWNER_PRIVATE
            else:
                out["defaulted_gone"] += 1
                private = placed_by.get((island.id, o["buyer"]))
            if private is None:
                out["defaulted_unknown"] += 1
            else:
                out["defaulted_private" if private else "defaulted_state"] += 1
            note("defaulted", island=island.id, ships=o["qty"] / MILLI, built=o["built"] / MILLI,
                 paid_share=round(share, 3), private=private, buyer_gone=buyer is None,
                 buyer_seized=bool(buyer is not None and SEIZED in buyer.economy))
        return original_cancel(island, config, yard, o, refund, claims)

    orders._cancel = cancel
    original_deliver = orders._deliver

    def deliver(island, defs, config, yard, o):
        out["delivered_ships"] += o["qty"] / MILLI
        return original_deliver(island, defs, config, yard, o)

    orders._deliver = deliver
    original_lend = banks.lend
    shipping_entities: set[str] = set()

    def lend(island, bank, borrower, amount, purpose, *args, **kwargs):
        if purpose == banks.WORKING and borrower in shipping_entities:
            out["working_loans"] += 1
            out["working_lent"] += amount
        return original_lend(island, bank, borrower, amount, purpose, *args, **kwargs)

    banks.lend = lend
    original_inject = banking_mod.Banking._inject

    def inject(island, f, payer, amount):
        entity = facility_entity(f.id)
        if entity not in shipping_entities:
            return original_inject(island, f, payer, amount)
        have = ledger.money(island, entity)
        original_inject(island, f, payer, amount)
        out["owner_injected"] += ledger.money(island, entity) - have
        return None

    banking_mod.Banking._inject = staticmethod(inject)
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["trade"]["order_funding"] = arm == "on"
        config = game.config
        run = game.engine.run_turn

        def run_turn(world):
            state["turn"] = world.turn + 1
            shipping_entities.clear()
            for island in world.islands.values():
                f = shipping_of(island, config)
                if f is not None:
                    shipping_entities.add(facility_entity(f.id))
            report = run(world)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            fleet = 0.0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                f = shipping_of(island, config)
                if f is not None:
                    fleet += ships.fleet(f) / MILLI
                    history = f.economy.get("ships_short", [])
                    if history and history[-1]:
                        out["ship_short_turns"] += 1
                    if SEIZED in f.economy:
                        key = (island.id, f.id)
                        if key not in seized_before:
                            seized_before.add(key)
                            private = f.owner == OWNER_PRIVATE
                            out["seized_private" if private else "seized_state"] += 1
                            note("shipping_seized", island=island.id, private=private,
                                 loans=[(x.purpose, banks.outstanding(island, x), x.arrears)
                                        for x in banks.loans_by_borrower(island, facility_entity(f.id))][:6])
                elif started(island) and port_of(island, config) is not None:
                    out["no_shipping_turns"] += 1
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(t.population for t in island.tiles)
            out["fleet_sum"] += fleet
            out["fleet_end"] = fleet
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.ships.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    summary = {k: v for k, v in out.items() if k != "events"}
    print("simulate の戻り値", code, json.dumps(summary, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.ships.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
