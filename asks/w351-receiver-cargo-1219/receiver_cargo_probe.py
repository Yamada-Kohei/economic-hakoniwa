"""管財人の商社は運ぶ途中の荷が着いてから畳む切り替え（firms.receiver_awaits_cargo、FM-83。W-351）の
切／入の測り。

切 = 前のまま（管財人の商社を取り壊すとき、運ぶ途中の荷を数えない。着いた荷は受け取る商社がなく代金なしで
国の倉庫に入る）、入 = 運ぶ途中の荷が着くまで（待ち始めてから firms.sale_turns まで）取り壊さず、新しい
仕入れを止めて待つ。台本が game.yaml の値を切り替える（版は同じ）。
simulate を --gate --out つきで回し、毎ターン数える:
- 管財人のもとの商社×ターン、新しく差し押さえられた商社、取り壊された商社、取り壊したときに運ぶ途中の荷の
  あった商社と、その荷の量
- 受け取る商社がなく国の倉庫に入った荷（便・トン・着いた島の値段での値打ち。荷下ろし _deliver で数える）
- 待ち始めた商社（統計 firms.receiver_awaiting_cargo）、待っている商社×ターン、上限で待つのをやめて
  取り壊した商社
- 港のある島で、動いている商社（待つ商社を除く）がない島×ターンと、商社の開き直し（ログ trader_opened・
  trader_opened_state）
- 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）

    python receiver_cargo_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name rc-on-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate
from hakoniwa_core.economy import SEIZED
from hakoniwa_core.modules import firms as firms_mod
from hakoniwa_core.modules import trade as trade_mod
from hakoniwa_core.trade import port_of, started, traders, traders_of
from hakoniwa_core.units import money_of

SWITCH = "receiver_awaits_cargo"


def _is_trader(config, f) -> bool:
    return f is not None and f.kind == config.get("trade.trader_facility")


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
        "trader_seized_turns": 0,
        "trader_seizures": 0,
        "trader_demolished": 0,
        "demolished_with_cargo": 0,
        "demolished_cargo_qty": 0.0,
        "cargo_lost_shipments": 0,
        "cargo_lost_qty": 0.0,
        "cargo_lost_value": 0.0,
        "awaiting_started": 0,
        "awaiting_turns": 0,
        "awaiting_capped": 0,
        "no_trader_turns": 0,
        "trader_reopened": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "events": [],  # 商社の差し押さえ・取り壊し・荷の行き先の記録（はじめの 200 件）
    }
    seized_before: set[tuple[int, int]] = set()
    gdp_history: list[float] = []

    def note(kind, **args):
        if len(out["events"]) < 200:
            out["events"].append({"kind": kind, **args})

    original_deliver = trade_mod._Round._deliver

    def deliver(self, island, s, port):
        fid = s.get("facility")
        if fid is not None and not _is_trader(self.config, island.facility(fid)):
            qty = sum(q for _, q in s["batches"])
            price = island.economy.prices.get(s["good"], 0)
            out["cargo_lost_shipments"] += 1
            out["cargo_lost_qty"] += qty / 1000
            out["cargo_lost_value"] += money_of(price, qty)
            note("cargo_lost", turn=self.turn, island=island.id, facility=fid, good=s["good"],
                 tons=qty / 1000)
        return original_deliver(self, island, s, port)

    trade_mod._Round._deliver = deliver
    original_foreclosures = firms_mod.EntryExit._foreclosures

    def foreclosures(self, island, ctx):
        config = ctx.config
        watch = {
            f.id: (traders.cargo_in_transit(f), traders.awaiting_cargo(f),
                   (f.economy.get(SEIZED) or {}).get(traders.AWAIT_CARGO))
            for f in island.facilities
            if _is_trader(config, f) and isinstance(f.economy.get(SEIZED), dict)
        }
        result = original_foreclosures(self, island, ctx)
        alive = {f.id for f in island.facilities}
        for fid, (cargo, waiting, since) in watch.items():
            if fid in alive:
                continue
            out["trader_demolished"] += 1
            if cargo > 0:
                out["demolished_with_cargo"] += 1
                out["demolished_cargo_qty"] += cargo / 1000
                if waiting:
                    out["awaiting_capped"] += 1
            note("trader_demolished", turn=ctx.turn, island=island.id, facility=fid,
                 cargo_tons=cargo / 1000, waited_since=since)
        return result

    firms_mod.EntryExit._foreclosures = foreclosures
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["firms"][SWITCH] = arm == "on"
        config = game.config
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            turn = world.turn
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                out["awaiting_started"] += int(s.get("firms.receiver_awaiting_cargo", 0) or 0)
                for e in island.log:
                    if e.kind in ("trader_opened", "trader_opened_state"):
                        out["trader_reopened"] += 1
                        note(e.kind, turn=turn, island=island.id)
                for f in island.facilities:
                    if not _is_trader(config, f) or not isinstance(f.economy.get(SEIZED), dict):
                        continue
                    out["trader_seized_turns"] += 1
                    key = (island.id, f.id)
                    if key not in seized_before:
                        seized_before.add(key)
                        out["trader_seizures"] += 1
                        note("trader_seized", turn=turn, island=island.id, facility=f.id,
                             cargo_tons=traders.cargo_in_transit(f) / 1000)
                    if traders.awaiting_cargo(f):
                        out["awaiting_turns"] += 1
                if started(island) and port_of(island, config) is not None:
                    working = [
                        f for f in traders_of(island, config, turn + 1)
                        if not traders.awaiting_cargo(f)
                    ]
                    if not working:
                        out["no_trader_turns"] += 1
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
    with open(f"{name}.cargo.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    summary = {k: v for k, v in out.items() if k != "events"}
    print("simulate の戻り値", code, json.dumps(summary, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.cargo.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
