"""港のない島のはしけ（lighter-1206、trade.lighter.enabled）。元は merchant-buy-1206 の台本。

off は trade.lighter.enabled を切（今の既定）、on は入にする。世界は両方の腕とも、建国した島に
open_for_business を呼んでから回す（遊ぶ人の建国と同じ道）。

--noport を付けた組（港を失った島の組）は、建国の後、経済のある島を番号の順に並べて 1 つおきに港を
取り除く（港も船も使えない国。AI 接続の試しで見つかった行き止まり）。港を取り除いた島ごとに、毎ターンの
港の有無・失業・GDP・物価・輸入（stats の import）・その島へ運んでいる荷の重さ・着いたのに下ろせず待つ荷の重さを noport_rows に書く。

w330 の数え（品切れ・島の値段の跳ね・名目 GDP のマイナス・10 ターンおきの実質 GDP と人口）は前と同じ。

    python lt_probe.py --arm off|on --scenario none --seed 1 --turns 120 --name lt-off-noport-none-s1 --noport
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from hakoniwa_core import simulate
from hakoniwa_core.trade import port_of, world_state

EVERY = 10
START = 151
LONG_RUN = 3  # 品切れが何ターン続いたら「長い品切れ」か
FAIL_KINDS = ("facility_bankrupt", "foreclosure_demolished", "facility_demolished")
REENTRY_KINDS = ("shipping_transferred", "shipping_fleet_to_warehouse", "shipping_successor", "shipping_reentry_blocked")
ARMS = ("off", "on")


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    noport = "--noport" in argv
    assert arm in ARMS
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        if a == "--noport":
            continue
        rest.append(a)
    original = simulate.load_game
    gdp_watch = {"island_turns": 0, "negative": 0}
    island_watch: dict[str, dict] = {"first": {}, "peak": {}}  # 島×財の値段（13 ターン目からの最初と最高）
    rows: list[dict] = []
    short = {"turns": Counter(), "long_turns": Counter(), "long_events": Counter()}
    stripped: list[int] = []  # 港を取り除いた島
    noport_rows: dict[str, list] = {}  # 島 → [ターン, 港の有無, 失業, GDP, 物価, 輸入, 運んでいる重さ, 浜で待つ重さ, 経済の形]
    ship = {"failures": [], "events": Counter()}

    def load_game(path=None):
        game = original(path)
        config = game.config
        config.raw["trade"]["lighter"]["enabled"] = arm == "on"
        shipping_kind = config.get("trade.shipping_facility")
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                found = island.economy.ext.get("shortage", {}) or {}
                for good, n in found.items():
                    short["turns"][good] += 1
                    if n >= LONG_RUN:
                        short["long_turns"][good] += 1
                    if n == LONG_RUN:
                        short["long_events"][good] += 1
                for entry in island.log:
                    if entry.kind in FAIL_KINDS and entry.args.get("facility") == shipping_kind:
                        ship["failures"].append({"t": t, "island": island.id, "kind": entry.kind})
                    if entry.kind in REENTRY_KINDS:
                        ship["events"][entry.kind] += 1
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
            if stripped:
                moving: Counter = Counter()
                beach: Counter = Counter()  # 着いたのに下ろせず待っている荷（arrive がこのターンより前）
                for s in world_state(world).get("shipments", []):
                    moving[s["to"]] += s.get("load", 0)
                    if s["arrive"] < t:
                        beach[s["to"]] += s.get("load", 0)
                for i in stripped:
                    island = world.islands.get(i)
                    if island is None or not island.has_economy:
                        continue
                    s_ = island.stats
                    noport_rows.setdefault(str(i), []).append([
                        t,
                        1 if port_of(island, config) is not None else 0,
                        s_.get("unemployment", 0) or 0,
                        s_.get("gdp", 0) or 0,
                        s_.get("cpi", 0) or 0,
                        s_.get("trade.imports", 0) or s_.get("imports", 0) or 0,
                        moving.get(i, 0),
                        beach.get(i, 0),
                        island.regime.get("economy", "?"),
                    ])
            for island in world.islands.values():
                if island.has_economy and t >= START:
                    gdp_watch["island_turns"] += 1
                    if (island.stats.get("gdp", 0) or 0) < 0:
                        gdp_watch["negative"] += 1
            if t % EVERY == 0:
                rows.extend(_rows(world, config))
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    from hakoniwa_core.founding import open_for_business

    make_world = simulate.generate_world

    def generate_world(seed, islands, config, defs, *a, **k):
        world = make_world(seed, islands, config, defs, *a, **k)
        for island in world.islands.values():
            if island.has_economy:
                open_for_business(island, defs, config, world.turn)
        if noport:
            kind = config.get("trade.port_facility")
            ids = sorted(i for i, x in world.islands.items() if x.has_economy)
            for i in ids[::2]:
                island = world.islands[i]
                island.facilities = [f for f in island.facilities if f.kind != kind]
                stripped.append(i)
        return world

    simulate.generate_world = generate_world
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out = {
        "arm": arm,
        "args": rest,
        "noport": noport,
        "every": EVERY,
        "rows": rows,
        "short": {k: dict(v) for k, v in short.items()},
        "ship": {**ship, "events": dict(ship["events"])},
        "gdp_watch": gdp_watch,
        "island_watch": island_watch,
        "stripped": stripped,
        "noport_rows": noport_rows,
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
        out.append(row)
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
