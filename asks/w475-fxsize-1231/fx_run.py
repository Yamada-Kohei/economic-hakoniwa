"""為替のレートを、中央銀行の受け身の注文が受け持った量の分だけ動かす形（台帳 W-475。FX-134 `fx.rate_moves_by_size`）を、
切と入で比べる。計算は変えず、game.yaml の値を替えるだけ。

腕: off = 版の既定のまま（切）、on = `fx.rate_moves_by_size` だけ入

数えは w444_planned_probe.py（--arm on = 今の main の既定と同じ）をそのまま使い、<名前>.json と <名前>.w444.json を同じ形で
書く。足した数えは <名前>.fx.json（"体制" は planned / mixed / market、"期間" は
w444_planned_probe.py の区切り）:
- boards: "体制|決済通貨か|期間" → 為替の板の [約定のあった板×月, 受け身の注文の段で決まった数, そのうち段の 1 割も約定しなかった数,
  さらに 1 段（値幅の 1/5）まるごと動いた数]。決済通貨か は、その国の貿易圏の決済通貨なら settle、ほかは other
- streak: "体制|期間" → 毎月ちょうど 1 段ずつ同じ向きに動く月が 12 続いた板の数（12 ごとに 1 つ）
- ppp: 終わりの 100 ターンの 3 ターンごとの [体制, 国内で作る費用（計画経済でなければ島の値段）÷（圏の値段 × レート）の、財の中央値]
- trade: "名前|体制|期間" → 初めの値段で数えた額の和。im = 買えた輸入、flow = 1 か月に流れる分として頼んだ輸入、money = そのうち
  外貨（決済通貨）が足りずに削った分、funds = 決済通貨が自国の通貨の圏で、自分のお金が足りずに削った分、room = 扱える重さで
  削った分、ex = 圏で売れた輸出
- cells: "名前|体制|期間" → 国×月の和。gdp・house（家計の消費）・gap（国営の商社の値段の差の補給 FX-52）・loss（赤字の補給 FX-133）・
  swap（中央銀行どうしの融通で借りている額）・waived（免除した利子の累計）・relief（組み替えて減らした借りの累計 FX-92）は、物価で
  割った額。n は国×月、people は人、swaps は融通の借りのある国×月
- regime: 国 → 終わりの体制、made: 国 → 作った事のある財

    python fx_run.py --arm on --scenario plan --seed 197 --turns 500 --name w475-on-full-plan-s197
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import types
from typing import Any

from hakoniwa_core import ledger, simulate, stock
from hakoniwa_core.economy import plan
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import trade as stage
from hakoniwa_core.trade import blocs, fx, traders
from hakoniwa_core.units import money_of

import w444_planned_probe as probe

SWITCH = "rate_moves_by_size"
STATS = {
    "gdp": "gdp",
    "house": "gdp.spend.households",
    "gap": "trade.price_gap_subsidies",
    "loss": "trade.loss_subsidies",
    "swap": "fx.swap.borrowed",
    "waived": "fx.swap.waived",
    "relief": "fx.swap.relieved_owed",
}


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ("off", "on"):
        raise SystemExit("--arm off|on が要る")
    name = argv[argv.index("--name") + 1]
    turns = int(argv[argv.index("--turns") + 1])
    out: dict[str, Any] = {"arm": arm, "switch": None, "turns": 0, "boards": {}, "streak": {}}
    out |= {"ppp": [], "trade": {}, "cells": {}, "regime": {}, "made": {}}
    made: dict[int, set[str]] = {}
    base: dict[str, int] = {}
    last: dict[str, Any] = {}
    runs: dict[tuple[int, int], tuple[int, int]] = {}  # 板 → (続いた数、下がりは負, 最後のターン)
    now = {"turn": 0}
    original = simulate.load_game
    clear, close = fx.clear, stage._Round._close
    missed, settle = stage._Round._note_missed, stage._Round._settle_bloc

    def key(island: Any) -> str:
        return f"{island.regime.get('economy')}|{probe.period(now['turn'])}"

    def worth(good: str, qty: int) -> int:
        return money_of(base.get(good, 0), qty)

    # --- 為替の板 -------------------------------------------------------------------------
    real = fx.auction
    board = types.SimpleNamespace(**{k: getattr(real, k) for k in dir(real) if k[:2] != "__"})

    def auctioned(buys, sells, *rest, **more):
        last["result"] = real.clear(buys, sells, *rest, **more)
        return last["result"]

    board.clear = auctioned

    def cleared(world, island, currency, book, width):
        before = fx.rate(island, currency)
        found = clear(world, island, currency, book, width)
        result, price = last["result"], found[0]
        home = any(b["currency"] == currency for b in blocs.member_of(world, island.id))
        row = out["boards"].setdefault(
            f"{island.regime.get('economy')}|{'settle' if home else 'other'}"
            f"|{probe.period(now['turn'])}",
            [0, 0, 0, 0],
        )
        step = 0
        if result.volume > 0:
            row[0] += 1
            down = result.price < before
            side, filled = (book.buys, result.bought) if down else (book.sells, result.sold)
            size = got = 0
            start = before  # 一つ手前の段（いちばん近い段なら前のレート）
            for (order, entity, _), taken in zip(side, filled, strict=True):
                if result.price == before or entity != ledger.CB or order.limit is None:
                    continue
                if order.limit == result.price:
                    size, got = size + order.quantity, got + taken
                elif min(result.price, start) < order.limit < max(result.price, start):
                    start = order.limit
            if size > 0:
                row[1] += 1
                if got * 10 < size:
                    row[2] += 1
                    row[3] += abs(price - start) * 10 >= abs(result.price - start) * 9
            tier = abs((result.low if down else result.high) - before) // fx.TIERS
            if tier and abs(abs(price - before) - tier) <= max(1, tier // 20):
                step = -1 if price < before else 1
        count, turn = runs.get((island.id, currency), (0, 0))
        kept = count if turn == now["turn"] - 1 and count * step > 0 else 0
        runs[(island.id, currency)] = (kept + step, now["turn"])
        if step and (kept + step) % 12 == 0:
            probe.add(out["streak"], key(island), 1)
        return found

    # --- 貿易の量 -------------------------------------------------------------------------
    def closed(self, *args):
        for (iid, _, good), by in self.fills.items():
            island = self.world.islands[iid]
            for fill in by.values():
                probe.add(out["trade"], f"im|{key(island)}", worth(good, fill.got))
                probe.add(out["trade"], f"flow|{key(island)}", worth(good, fill.flow))
        return close(self, *args)

    def noted(self, island, f, entity, good, terms, cut_capacity, cut_money, currency):
        name = "funds" if currency == island.id else "money"
        probe.add(out["trade"], f"{name}|{key(island)}", worth(good, cut_money))
        probe.add(out["trade"], f"room|{key(island)}", worth(good, cut_capacity))
        return missed(self, island, f, entity, good, terms, cut_capacity, cut_money, currency)

    def settled(self, bloc, good, price, result, bids, asks):
        had = {(a.island, a.facility.id): stock.total(a.facility.stock, good) for a in asks}
        done = settle(self, bloc, good, price, result, bids, asks)
        for ask in {(a.island, a.facility.id): a for a in asks}.values():
            left = stock.total(ask.facility.stock, good)
            gone = max(0, had[ask.island, ask.facility.id] - left)
            island = self.world.islands[ask.island]
            probe.add(out["trade"], f"ex|{key(island)}", worth(good, gone))
        return done

    # --- 国ごと ---------------------------------------------------------------------------
    def parity(island: Any) -> float | None:
        costs = (plan.state_of(island).get("costs") or {}) if traders.is_planned(island) else {}
        supply = {m.good: m.supply for m in island.markets}
        found = []
        for view in traders.views(island).values():
            c = view.get("currency")
            if c is None or not (c == island.id or fx.has_rate(island, c)):
                continue
            rate = 1.0 if c == island.id else fx.rate(island, c) / 10_000
            for good, price in view.get("prices", {}).items():
                if good in ("electricity", "services") or not price or not supply.get(good):
                    continue
                home = costs.get(good) or island.economy.prices.get(good)
                if home:
                    found.append(home / (price * rate))
        return statistics.median(found) if found else None

    def look(island: Any) -> None:
        s, k = island.stats, key(island)
        out["regime"][str(island.id)] = island.regime.get("economy")
        for stat, value in s.items():
            if stat.startswith("production.") and value > 0:
                made.setdefault(island.id, set()).add(stat[11:])
        cpi = float(s.get("cpi", 0) or 0)
        probe.add(out["cells"], f"n|{k}", 1)
        people = s.get("population", 0) or 0
        probe.add(out["cells"], f"people|{k}", people)
        if s.get("fx.swap.borrowed", 0):
            probe.add(out["cells"], f"swaps|{k}", 1)
        if cpi:
            for label, stat in STATS.items():
                value = s.get(stat, 0) or 0
                if value:
                    probe.add(out["cells"], f"{label}|{k}", value * 100.0 / cpi)
        if now["turn"] > turns - 100 and now["turn"] % 3 == 0:
            ratio = parity(island)
            if ratio:
                out["ppp"].append([island.regime.get("economy"), round(ratio, 4)])

    def load_game(path=None):
        game = original(path)
        raw = game.config.raw["fx"]
        if raw[SWITCH] is not False:  # 名前の無い版は KeyError で止まる
            raise SystemExit(f"fx.{SWITCH} の既定が切でない版")
        raw[SWITCH] = arm == "on"
        out["switch"] = bool(game.config.get(f"fx.{SWITCH}"))
        out["same"] = bool(game.config.get("market.search_past_bids"))
        run = game.engine.run_turn

        def run_turn(world):
            now["turn"] = world.turn + 1
            if not base:
                one = world.islands[min(world.islands)]
                base.update(initial_prices(game.defs, game.config, one.resources))
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    fx.auction, fx.clear = board, cleared
    stage._Round._close, stage._Round._note_missed = closed, noted
    stage._Round._settle_bloc = settled
    code = probe.main(["--arm", "on", *argv])
    out["made"] = {str(i): sorted(goods) for i, goods in sorted(made.items())}
    with open(f"{name}.fx.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    rows = [sum(v[i] for v in out["boards"].values()) for i in range(4)]
    print("腕", arm, "板", rows, "12 か月続き", sum(out["streak"].values()))
    return code or (0 if os.path.exists(f"{name}.fx.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
