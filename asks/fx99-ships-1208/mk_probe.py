"""FX-99 と輸送船の 1 隻単位の比べ（fx99-ships-1208）: off は今の main（trade.order_abroad 切、輸送船は lot
なし）、on は FX-99（造船所のない島の海運業が同じ圏の他国の造船所に注文）と輸送船の lot: 1（既定）。
market.whole_units はどちらも入（自動車・自動車部品は両方とも 1 単位）、trade.min_shipment はどちらも 0。
台本は mk52-cars-1208 の写しで、切り替えと 1 つずつ数える財に輸送船を足し、他国の注文の数を足した。
版は枝 claude/project-thread-vs9wlk。パッチ無し（off は台本が lots.size の輸送船を 1 にする）。

    python mk_probe.py --arm off|on --scenario none --seed 1 --turns 120 --name mk-off-found-none-s1
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from hakoniwa_core import lots, simulate
from hakoniwa_core.trade import blocs, island_state, port_of, shipping_of, ships

EVERY = 10
START = 151
LONG_RUN = 3  # 品切れが何ターン続いたら「長い品切れ」か
FAIL_KINDS = ("facility_bankrupt", "foreclosure_demolished", "facility_demolished")
REENTRY_KINDS = ("shipping_transferred", "shipping_fleet_to_warehouse", "shipping_successor", "shipping_reentry_blocked")
ARMS = {"off": (True, 0, False), "on": (True, 0, True)}  # whole_units, min_shipment, FX-99＋輸送船の lot
LOT_GOODS = ("transport_ship", "automobile", "auto_parts")
ABROAD_KINDS = ("ship_order_abroad_placed", "ship_order_abroad_arrived", "ship_order_abroad_cancelled",
                "ship_order_abroad_defaulted", "ship_order_delivered")
SHIP = "transport_ship"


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
    gdp_watch = {"island_turns": 0, "negative": 0}
    jobless_watch = {"island_turns": 0, "over20": 0}
    # MK-52: 1 つずつ数える財の島の市場の約定・船で着いた荷の端（1 単位に満たない端のある島×財×ターン、37 ターン
    # 目から）と、約定の量の合計・生産の合計（見せる単位）・最終ターンの船団
    lot_watch = {"frac_trades": 0, "trades": 0, "frac_cargo": 0, "cargo": 0, "volume": Counter(),
                 "production": Counter(), "fleet": 0.0}
    # MK-53: 37 ターン目からの着いた荷の数・見せる単位で 1 単位に満たない荷の数・着いた量の合計（計算の量）
    cargo_watch = {"arrivals": 0, "tiny": 0, "volume": 0.0}
    # FX-99: 他国の注文の出した・着いた・取り消した数と隻数、島の造船所の引き渡し（37 ターン目から）
    abroad_watch = {"events": Counter(), "ships": Counter()}
    # 場面 none の島は貿易をしないので切と入が同じになり、比を薄めるだけ（1 回目で 7,271 が両方に同じ）。数えない
    none_world = rest[rest.index("--scenario") + 1] == "none" if "--scenario" in rest else False
    price_watch: dict[str, dict] = {"first": {}, "peak": {}}
    island_watch: dict[str, dict] = {"first": {}, "peak": {}}  # 島×財の値段（13 ターン目からの最初と最高）
    streak: Counter = Counter()  # 島×財 → 約定 0・売り 0 で 9% 以上上がった月が続いた数
    ratchets: dict[str, list] = {}  # 12 か月以上続いた島×財 → [始まりのターン, 一番長い続き, 最高値]
    rows: list[dict] = []
    last_price: dict[str, int] = {}
    found_rows: dict[str, list] = {}  # 島 → [ターン, 失業, GDP, 純公的債務, 物価, 経済の形]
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
        game.config.raw["market"]["whole_units"] = cap_on[0]
        game.config.raw["trade"]["min_shipment"] = cap_on[1]
        game.config.raw["trade"]["order_abroad"] = cap_on[2]
        if not cap_on[2]:  # 今の main と同じく、輸送船は lot なし
            size = lots.size

            def no_ship_lot(goods_defs, good, _size=size):
                return 1 if good == SHIP else _size(goods_defs, good)

            lots.size = no_ship_lot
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
                if island.has_economy and t <= 120:
                    s_ = island.stats
                    found_rows.setdefault(str(island.id), []).append([
                        t, s_.get("unemployment", 0) or 0, s_.get("gdp", 0) or 0,
                        s_.get("net_public_debt", 0) or 0, s_.get("cpi", 0) or 0,
                        island.regime.get("economy", "?"),
                    ])
            for island in world.islands.values():
                if not island.has_economy or t < 37:
                    continue
                for rec in island.markets:
                    if rec.good == SHIP and rec.volume > 0:
                        lot_watch["volume"][SHIP] += rec.volume / 1000
                    if rec.good in LOT_GOODS and rec.volume > 0:
                        lot_watch["trades"] += 1
                        lot_watch["volume"][rec.good] += rec.volume / 1000
                        if rec.volume % 1000:
                            lot_watch["frac_trades"] += 1
                for entry in island.log:
                    if entry.kind in ABROAD_KINDS:
                        abroad_watch["events"][entry.kind] += 1
                        abroad_watch["ships"][entry.kind] += entry.args.get("count", 0) or 0
                    if entry.kind == "cargo_arrived":
                        g_ = entry.args.get("good")
                        raw_ = entry.args.get("amount", 0) or 0
                        cargo_watch["arrivals"] += 1
                        cargo_watch["volume"] += raw_
                        if raw_ * (game.defs.goods.get(g_, {}).get("display_scale", 1) or 1) < 1 - 1e-9:
                            cargo_watch["tiny"] += 1
                    if entry.kind == "cargo_arrived" and entry.args.get("good") in LOT_GOODS:
                        lot_watch["cargo"] += 1
                        amount = entry.args.get("amount", 0) or 0
                        if abs(amount - round(amount)) > 1e-9:
                            lot_watch["frac_cargo"] += 1
                for good in LOT_GOODS + (SHIP,):
                    lot_watch["production"][good] += island.stats.get(f"production.{good}", 0) or 0
            for island in world.islands.values():
                if island.has_economy and t >= 37 and not none_world:
                    jobless_watch["island_turns"] += 1
                    if (island.stats.get("unemployment", 0) or 0) > 0.2:
                        jobless_watch["over20"] += 1
            for island in world.islands.values():
                if island.has_economy and t >= START:
                    gdp_watch["island_turns"] += 1
                    if (island.stats.get("gdp", 0) or 0) < 0:
                        gdp_watch["negative"] += 1
            for bloc in blocs.blocs(world):
                for good, price in bloc.get("prices", {}).items():
                    if price and price > 0:
                        key = f"{bloc['id']}:{good}"
                        first = price_watch["first"].setdefault(key, [t, price])
                        peak = price_watch["peak"].get(key)
                        if peak is None or price > peak[1]:
                            price_watch["peak"][key] = [t, price]
            fleet = 0.0
            for island in world.islands.values():
                f_ = shipping_of(island, config) if island.has_economy else None
                if f_ is not None:
                    fleet += ships.fleet(f_) / 1000
            lot_watch["fleet"] = fleet  # 最後のターンの値が残る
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
        "jobless_watch": jobless_watch,
        "cargo_watch": cargo_watch,
        "abroad_watch": {k: dict(v) for k, v in abroad_watch.items()},
        "lot_watch": {**lot_watch, "volume": dict(lot_watch["volume"]),
                      "production": dict(lot_watch["production"])},
        "price_watch": price_watch,
        "island_watch": island_watch,
        "ratchets": ratchets,
        "found_rows": found_rows,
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
