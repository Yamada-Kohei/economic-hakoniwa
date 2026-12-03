"""余った古い船の解体（trade.ship_exit。W-298）と製油所の化学品寄りの作り方（firms.refinery_cracking。倭国さんの
要望 C）を、既定で入にしてよいかの測り。

simulate を --gate --out つきで回し（崩れの数え）、実行時に config を書き換えて切／入を選ぶ（game.yaml は
書き換えない。製油所の作り方は定義を読み込むときに入れ外しするので、config を読んだ直後に書く）。
毎ターンの終わりに次を数え、<名前>.dflt.json に書く:

- 品切れ（島の economy.ext["shortage"]）: 財ごとの島×ターン、3 ターン以上続く島×ターン、3 ターン目に達した回数
- 海運（151 ターン以降）: 港のある島×ターン、うち地元の海運の会社が無い島×ターン、船が足りずに荷を残した
  島×ターン（ships_short の最後）、地元の海運が運んだ量、他国・借りの船に払った運賃、解体の記録（ships_exited）
- 製油所（10 ターンおき）: 製油所の数と、化学品寄りの作り方（petrochemical）で動いている数
- 10 ターンおき、経済の形ごとに: 人口、GDP、実質 GDP、物価指数の合計と島の数

    python exit_oil_probe.py --arm off|exit|crack|both --scenario plan --seed 17 --turns 1200 --name oe3-off-long-plan-s17
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from hakoniwa_core import game as game_module
from hakoniwa_core import simulate
from hakoniwa_core.trade import port_of, shipping_of

EVERY = 10
START = 151
LONG_RUN = 3  # 品切れが何ターン続いたら「長い品切れ」か
FAIL_KINDS = ("facility_bankrupt", "foreclosure_demolished", "facility_demolished")
EXIT_KIND = "ships_exited"
ARMS = {
    "off": (False, False),
    "exit": (True, False),
    "crack": (False, True),
    "both": (True, True),
}
CRACK = "petrochemical"


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    exit_on, crack_on = ARMS[arm]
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
    rows: list[dict] = []
    short = {"turns": Counter(), "long_turns": Counter(), "long_events": Counter()}
    short_by_regime: dict[str, dict[str, Counter]] = {}
    ship = {
        "port_island_turns": 0,
        "port_no_firm_turns": 0,
        "firm_turns": 0,
        "carried": 0,
        "freight_paid": 0,
        "failures": [],
        "exits": [],
        "ship_short_turns": 0,
    }
    refine = {"island_turns": 0, "chem_short": 0, "fuel_short": 0}

    load_config = game_module.load_config

    def switched_config(*a, **k):
        config = load_config(*a, **k)
        config.raw["trade"]["ship_exit"]["enabled"] = exit_on
        config.raw["firms"]["refinery_cracking"] = crack_on
        return config

    game_module.load_config = switched_config

    def load_game(path=None):
        game = original(path)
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
                if any(f_.kind == "refinery" and f_.built for f_ in island.facilities):
                    refine["island_turns"] += 1
                    refine["chem_short"] += int("chemicals" in found)
                    refine["fuel_short"] += int("fuel" in found)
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
                    if entry.kind == EXIT_KIND:
                        ship["exits"].append({"t": t, "island": island.id, "count": entry.args.get("count")})
                if t < START:
                    continue
                has_port = port_of(island, config) is not None
                f = shipping_of(island, config)
                if has_port:
                    ship["port_island_turns"] += 1
                    if f is None:
                        ship["port_no_firm_turns"] += 1
                if f is not None:
                    if (f.economy.get("ships_short") or [0])[-1]:
                        ship["ship_short_turns"] += 1
                    ship["firm_turns"] += 1
                    loads = f.economy.get("carried", [])
                    ship["carried"] += loads[-1] if loads else 0
                ship["freight_paid"] += island.stats.get("import.freight", 0) or 0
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
        "ship": ship,
        "refine": refine,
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
            "refineries": 0,
            "cracking": 0,
            "fleet": 0,
        }
        for island in islands:
            s = island.stats
            row["population"] += sum(t.population for t in island.tiles)
            gdp = s.get("gdp", 0) or 0
            cpi = s.get("cpi", 0) or 0
            row["gdp"] += gdp
            row["real_gdp"] += gdp * 100.0 / cpi if cpi else 0.0
            row["cpi_sum"] += cpi
            if port_of(island, config) is not None and shipping_of(island, config) is None:
                row["port_no_firm"] += 1
            shipping = shipping_of(island, config)
            if shipping is not None:
                row["fleet"] += sum(q for _, q in shipping.economy.get("fleet", []))
            for f in island.facilities:
                if f.kind == "refinery" and f.built:
                    row["refineries"] += 1
                    row["cracking"] += 1 if f.recipe == CRACK else 0
        out.append(row)
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
