"""lf2-why: lf2-rail2-1223 と同じ回し（計算は変えない。digest が同じになる）に、貨物駅の運賃がどこで減るかの記録を
足す。わけの分からない赤字が続いた 3 つの駅（independent 種 2 の島 47・plan 種 3 の島 44・open 種 1 の島 8）のため。

駅の運賃は「人・燃料・設備の傷みの費用 × 1.1」で決めるので、荷に合わせて人を雇えば赤字にならないはず。約定ごとに
次の 4 つの額を数え、どこで減るかを分ける（どれもその年の和）:

- full: 率の上限（freight.max_rate）を掛ける前の運賃（荷主が選ぶ時に見る額。率を決めた時の値段で）
- cut: 上限を掛けた後の運賃（full との差 = 上限で取れない分）
- rate: 1 万分の 1 の率に丸めた後の運賃（cut との差 = 丸め）
- paid: 約定で払われた額（rate との差 = 約定の値段が、率を決めた時の値段と違う分と切り捨て）

ほかに、荷の手間 × 賃金（need。運べた割合を掛ける）と、帳簿の人件費（wages）を並べる（差 = 余った人）。

    python rail_why.py --watch 47 --arm rail --lay 120 --t0 150 --scenario independent --seed 2 --turns 300 --name ...
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from hakoniwa_core.economy import freight as fr
from hakoniwa_core.economy import rail
from hakoniwa_core.trade import unit_tons
from hakoniwa_core.units import BASIS, QUANTITY_SCALE

import rail_probe as probe

NAMES = ("full", "cut", "rate", "paid", "tons", "labor")
TOP = 6  # 見る島の外の駅は、減った額の大きい順にこの数の財だけ残す

# id(Ride) → (Ride, 上限の前の率, 上限の後の率, 率を決めた時の値段)。ターンごとに捨てる
seen: dict[int, tuple] = {}
turn: dict[int, dict[str, list[float]]] = {}  # 島 → 財 → NAMES の和（このターン）
years: dict[int, dict[str, Any]] = {}  # 島 → この年の和
out: dict[str, Any] = {"watch": [], "missed": 0, "years": []}


def install() -> None:
    mix, add, rate = fr._Rates._mix, fr._Mix.add, fr._Mix.rate
    book, record = fr.Depot.book, probe.record

    def priced_mix(self: Any, good: str) -> Any:
        found = mix(self, good)
        found.price, found.full = max(1, self.prices.get(good, 1)), 0.0
        return found

    def watched_add(self: Any, qty: int, distance: Any, trip: Any) -> None:
        before = self.chosen
        add(self, qty, distance, trip)
        if self.chosen != before:  # 鉄道を選んだ荷
            self.full += qty * self.terms.share * self.terms.fare(trip) * self.per_ton

    def watched_rate(self: Any) -> int:
        found = rate(self)
        if isinstance(found, fr.Fare):
            whole = self.whole
            seen[id(found.ride)] = (found.ride, self.full / whole, self.by_rail / whole, self.price)
        return found

    def watched_book(self: Any, good: str, qty: int, paid: int, *rates: int) -> None:
        book(self, good, qty, paid, *rates)
        rides = [r for r in rates if isinstance(r, fr.Fare)]
        if not rides:
            return
        units, tons = qty / QUANTITY_SCALE, unit_tons(self.defs, good)
        row = turn.setdefault(self.island.id, {}).setdefault(good, [0.0] * len(NAMES))
        for r in rides:
            found = seen.get(id(r.ride))
            if found is None:
                out["missed"] += 1
                continue
            ride, full, cut, price = found
            value = units * price / BASIS
            for k, v in enumerate((full * value, cut * value, fr.rail_part(r) * value)):
                row[k] += v
            row[4] += units * tons * ride.tons / 2
            row[5] += units * tons * ride.labor / 2
        row[3] += paid

    def watched_record(o: dict, island: Any, defs: Any, config: Any, t: int, t0: int, p: str) -> None:
        station = rail.station_of(island, config) if rail.on(config) else None
        if station is not None:
            blank = {"goods": {}, "wages": 0.0, "need": 0.0, "wage": 0.0, "n": 0}
            year = years.setdefault(island.id, blank)
            share = station.economy.get(rail.SHARE, 0) / BASIS
            wage = rail.wage_of(island, config, station)
            items = next((b.items for b in island.books if b.facility == station.id), {})
            year["wages"] += items.get("wages", 0)
            year["wage"] += wage
            year["n"] += 1
            for good, row in turn.get(island.id, {}).items():
                year["need"] += row[5] * share * wage
                kept = year["goods"].setdefault(good, [0.0] * len(NAMES))
                for k, v in enumerate(row):
                    kept[k] += v
            if (t - t0) % probe.YEAR == 0:
                close(island, defs, t, years.pop(island.id))
        record(o, island, defs, config, t, t0, p)

    def close(island: Any, defs: Any, t: int, year: dict) -> None:
        goods = sorted(year["goods"].items(), key=lambda kv: kv[1][3] - kv[1][0])
        prices, wage = island.economy.prices, year["wage"] / year["n"]
        kept = goods if island.id in out["watch"] else goods[:TOP]
        out["years"].append(
            {
                "turn": t,
                "island": island.id,
                "n": year["n"],
                "wage": round(wage),
                "wages": round(year["wages"]),
                "need": round(year["need"]),
                "total": [round(sum(row[k] for _, row in goods)) for k in range(len(NAMES))],
                # 財 → [NAMES の額と量, 年の終わりの 1 トンの値段 ÷ 賃金]
                "goods": {
                    g: [
                        *(round(v) for v in row),
                        round(prices.get(g, 0) / unit_tons(defs, g) / wage, 2),
                    ]
                    for g, row in kept
                },
            }
        )

    fr._Rates._mix, fr._Mix.add, fr._Mix.rate = priced_mix, watched_add, watched_rate
    fr.Depot.book, probe.record = watched_book, watched_record


def main(argv: list[str]) -> int:
    watch, rest = probe.take(argv, "--watch")
    name = probe.take(rest, "--name")[0]
    out["watch"] = [int(i) for i in (watch or "").split(",") if i]
    install()
    load_game = probe.simulate.load_game

    def loaded(path: Any = None) -> Any:
        game = load_game(path)
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            seen.clear()
            turn.clear()
            return run(world)

        game.engine.run_turn = run_turn
        return game

    # rail_probe.main は simulate.load_game を自分の物に差し替え、その中で元の load_game を 2 度呼ぶ。元の側に
    # 記録の掃除を足す
    probe.simulate.load_game = loaded
    code = probe.main(rest)
    with open(f"{name}.why.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("率の記録が見つからなかった約定", out["missed"], "駅×年", len(out["years"]))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
