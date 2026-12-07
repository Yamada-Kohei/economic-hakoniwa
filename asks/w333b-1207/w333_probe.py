"""W-333 売りのない月の買いだけの気配に、国営の独立採算の施設の買いを数えない切り替え
（market.quote_without_state_firms、MK-50）の切／入の測り（w333b-1207）。台本は w330-ship-bid-1205 の写しで、
切り替えの名前と、中央銀行の国債の持ち高の見張り（gdp_watch.cb_heavy・cb_peak）だけ足した。

simulate を --gate --out つきで回し（崩れの数え）、config の raw を実行時に書き換えて切／入を選ぶ
（game.yaml は書き換えない）。毎ターンの終わりに次を数え、<名前>.dflt.json に書く:

- 品切れ（島の economy.ext["shortage"]）: 財ごとの島×ターン、3 ターン以上続いた島×ターン（long_turns）
- 島の値段の跳ね（island_watch）と、約定 0・売り 0 のまま 1 か月 9% 以上の上がりが 12 か月以上続いた
  島×財（ratchets）
- 151 ターン以降の名目 GDP がマイナスの島×ターン、中央銀行の国債の持ち高（bonds.central_bank）が
  その島の名目 GDP（月）の 120 か月分を超えた島×ターン（cb_heavy）と、持ち高 ÷ 名目 GDP の最大（cb_peak）
- 10 ターンおき、経済の形ごとに: 人口、GDP、実質 GDP、物価指数の合計と島の数

    python w333_probe.py --arm off|on --scenario plan --seed 17 --turns 1200 --name sb-off-long-plan-s17
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from hakoniwa_core import simulate
from hakoniwa_core.trade import blocs, island_state, port_of, shipping_of

EVERY = 10
START = 151
LONG_RUN = 3  # 品切れが何ターン続いたら「長い品切れ」か
FAIL_KINDS = ("facility_bankrupt", "foreclosure_demolished", "facility_demolished")
REENTRY_KINDS = ("shipping_transferred", "shipping_fleet_to_warehouse", "shipping_successor", "shipping_reentry_blocked")
ARMS = {"off": False, "on": True}


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    cap_on = ARMS[arm]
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
    gdp_watch = {"island_turns": 0, "negative": 0, "cb_heavy": 0, "cb_peak": 0.0}
    price_watch: dict[str, dict] = {"first": {}, "peak": {}}
    island_watch: dict[str, dict] = {"first": {}, "peak": {}}  # 島×財の値段（13 ターン目からの最初と最高）
    streak: Counter = Counter()  # 島×財 → 約定 0・売り 0 で 9% 以上上がった月が続いた数
    ratchets: dict[str, list] = {}  # 12 か月以上続いた島×財 → [始まりのターン, 一番長い続き, 最高値]
    rows: list[dict] = []
    last_price: dict[str, int] = {}
    short = {"turns": Counter(), "long_turns": Counter(), "long_events": Counter()}
    short_by_regime: dict[str, dict[str, Counter]] = {}
    ship = {
        "port_island_turns": 0,
        "port_no_firm_turns": 0,
        "firm_turns": 0,
        "carried": 0,
        "freight_paid": 0,
        "failures": [],
        "events": Counter(),
        "short_load_turns": 0,
    }

    def load_game(path=None):
        game = original(path)
        game.config.raw["market"]["quote_without_state_firms"] = cap_on
        config = game.config
        shipping_kind = config.get("trade.shipping_facility")
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                regime = island.regime.get("economy", "?")
                found = island.economy.ext.get("shortage", {}) or {}
                by = short_by_regime.setdefault(
                    regime, {"turns": Counter(), "long_turns": Counter(), "long_events": Counter()}
                )
                for good, n in found.items():
                    short["turns"][good] += 1
                    by["turns"][good] += 1
                    if n >= LONG_RUN:
                        short["long_turns"][good] += 1
                        by["long_turns"][good] += 1
                    if n == LONG_RUN:
                        short["long_events"][good] += 1
                        by["long_events"][good] += 1
                for entry in island.log:
                    if entry.kind in FAIL_KINDS and entry.args.get("facility") == shipping_kind:
                        ship["failures"].append({"t": t, "island": island.id, "kind": entry.kind})
                    if entry.kind in REENTRY_KINDS:
                        ship["events"][entry.kind] += 1
                if t < START:
                    continue
                has_port = port_of(island, config) is not None
                f = shipping_of(island, config)
                if has_port:
                    ship["port_island_turns"] += 1
                    if f is None:
                        ship["port_no_firm_turns"] += 1
                if f is not None:
                    ship["firm_turns"] += 1
                    loads = f.economy.get("carried", [])
                    ship["carried"] += loads[-1] if loads else 0
                ship["freight_paid"] += island.stats.get("import.freight", 0) or 0
                if (island_state(island).get("reentry_short_load") or 0) > 0:
                    ship["short_load_turns"] += 1
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                for rec in island.markets:
                    key = f"{island.id}:{rec.good}"
                    price = rec.price or 0
                    if t >= 13 and price > 0:
                        island_watch["first"].setdefault(key, [t, price])
                        peak = island_watch["peak"].get(key)
                        if peak is None or price > peak[1]:
                            island_watch["peak"][key] = [t, price]
                    prev = last_price.get(key)
                    last_price[key] = price
                    if rec.volume <= 0 and (rec.supply or 0) <= 0 and prev and price >= prev * 1.09:
                        streak[key] += 1
                        if streak[key] >= 12:
                            r = ratchets.setdefault(key, [t - 11, 0, 0])
                            r[1] = max(r[1], streak[key])
                            r[2] = max(r[2], price)
                    else:
                        streak[key] = 0
            for island in world.islands.values():
                if island.has_economy and t >= START:
                    gdp_watch["island_turns"] += 1
                    gdp = island.stats.get("gdp", 0) or 0
                    if gdp < 0:
                        gdp_watch["negative"] += 1
                    cb = island.stats.get("bonds.central_bank", 0) or 0
                    if gdp > 0:
                        gdp_watch["cb_peak"] = max(gdp_watch["cb_peak"], cb / gdp)
                        if cb > 120 * gdp:
                            gdp_watch["cb_heavy"] += 1
            for bloc in blocs.blocs(world):
                for good, price in bloc.get("prices", {}).items():
                    if price and price > 0:
                        key = f"{bloc['id']}:{good}"
                        first = price_watch["first"].setdefault(key, [t, price])
                        peak = price_watch["peak"].get(key)
                        if peak is None or price > peak[1]:
                            price_watch["peak"][key] = [t, price]
            if t % EVERY == 0:
                rows.extend(_rows(world, config))
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out = {
        "arm": arm,
        "args": rest,
        "every": EVERY,
        "rows": rows,
        "short": {k: dict(v) for k, v in short.items()},
        "short_by_regime": {r: {k: dict(v) for k, v in d.items()} for r, d in short_by_regime.items()},
        "ship": {**ship, "events": dict(ship["events"])},
        "gdp_watch": gdp_watch,
        "price_watch": price_watch,
        "island_watch": island_watch,
        "ratchets": ratchets,
    }
    with open(f"{name}.dflt.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    # 崩れがあると simulate は 1 を返す。結果のファイルができていれば測りとしては済み
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


def _rows(world, config) -> list[dict]:
    groups: dict[str, list] = {}
    for island in world.islands.values():
        if island.has_economy:
            groups.setdefault(island.regime.get("economy", "?"), []).append(island)
    out = []
    for regime, islands in sorted(groups.items()):
        row = {
            "turn": world.turn,
            "regime": regime,
            "islands": len(islands),
            "population": 0,
            "gdp": 0.0,
            "real_gdp": 0.0,
            "cpi_sum": 0.0,
            "port_no_firm": 0,
            "island_real": {},  # 島ごとの実質 GDP（同じ島どうしの比の中央値を出すため）
        }
        for island in islands:
            s = island.stats
            row["population"] += sum(t.population for t in island.tiles)
            gdp = s.get("gdp", 0) or 0
            cpi = s.get("cpi", 0) or 0
            row["gdp"] += gdp
            row["real_gdp"] += gdp * 100.0 / cpi if cpi else 0.0
            if cpi:
                row["island_real"][str(island.id)] = gdp * 100.0 / cpi
            row["cpi_sum"] += cpi
            if port_of(island, config) is not None and shipping_of(island, config) is None:
                row["port_no_firm"] += 1
        out.append(row)
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
