"""標準の計画の建て増しの 2 回目の別の形（PR #713、既定は切）の切／入の測り。on は
autoplan.power_room（電気が発電の余裕に入らなければ発電所を先に）と stalled_feed（原料待ち・電気待ちの
作り手を先に候補に回すが止めない）を入、power は power_room だけ。ほかの切り替えはどの腕でも切。

simulate を --gate --out つきで回し（崩れの数え）、10 ターンおきに経済の形（市場・混合・計画）ごとに
次を <名前>.plants.json に書く:

- 見る財（機械・鋼鉄・部品・自動車・化学品・アルミ・電力）ごとに、建った作り手の数、島の生産
  （stats の production.<財>）、作り手の止まりの内訳（全力に足りない割合を stops の組で。原料待ちは
  待っている財ごとにも）
- 人口、GDP、実質 GDP（GDP ÷ 物価指数 × 100 を島ごとに足す）、建った施設と工事中の施設の数
- 化学品の品切れの島の数と、品切れの島×財の数（records の shortage）

    python restrain_probe.py --switch off|on|power --scenario plan --seed 1 --turns 1200 --name rs-on-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stops

WATCH = ("machinery", "steel", "auto_parts", "automobile", "chemicals", "aluminium", "electricity")
SWITCHES = ("stalled_inputs", "stalled_power", "stalled_feed", "unsold_stop", "power_room")
ARMS = {"off": (), "on": ("power_room", "stalled_feed"), "power": ("power_room",)}
EVERY = 10


def main(argv: list[str]) -> int:
    switch = argv[argv.index("--switch") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--switch", "--name"):
            skip = True
            continue
        rest.append(a)
    original = simulate.load_game
    rows: list[dict] = []

    def load_game(path=None):
        game = original(path)
        for key in SWITCHES:
            game.config.raw["autoplan"][key] = key in ARMS[switch]
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            if world.turn % EVERY == 0:
                rows.extend(_rows(world, game))
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.plants.json", "w", encoding="utf-8") as fh:
        json.dump({"switch": switch, "args": rest, "every": EVERY, "rows": rows}, fh)
    # 崩れがあると simulate は 1 を返す。結果のファイルができていれば測りとしては済み
    return 0 if os.path.exists(f"{name}.json") else (code or 1)


def _rows(world, game) -> list[dict]:
    defs, config = game.defs, game.config
    groups: dict[str, list] = {}
    for island in world.islands.values():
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
            "built": 0,
            "sites": 0,
            "chem_short_islands": 0,
            "short_pairs": 0,
            "goods": {},
        }
        goods = {g: {"plants": 0, "production": 0.0, "idle": Counter(), "waiting": Counter()} for g in WATCH}
        for island in islands:
            s = island.stats
            row["population"] += sum(t.population for t in island.tiles)
            gdp = s.get("gdp", 0) or 0
            cpi = s.get("cpi", 0) or 0
            row["gdp"] += gdp
            row["real_gdp"] += gdp * 100.0 / cpi if cpi else 0.0
            short = island.economy.ext.get("shortage", {}) or {}
            row["short_pairs"] += len(short)
            row["chem_short_islands"] += 1 if "chemicals" in short else 0
            for g in WATCH:
                goods[g]["production"] += s.get(f"production.{g}", 0) or 0
            for f in island.facilities:
                if fac.is_housing(config, f):
                    continue
                if not f.built:
                    row["sites"] += 1
                    continue
                row["built"] += 1
                made = set(fac.recipe_of(defs, f)["outputs"]) & set(WATCH)
                if not made:
                    continue
                lost = (fac.FULL - min(fac.FULL, max(0, f.operating_rate))) / fac.FULL
                group = stops.show(config, f.status, f.ext).group
                for g in made:
                    goods[g]["plants"] += 1
                    if lost > 0:
                        goods[g]["idle"][group] += lost
                        if stops.short_of_inputs(config, f.status):
                            goods[g]["waiting"][stops.short_good(f.status)] += lost
        row["goods"] = {
            g: {
                "plants": v["plants"],
                "production": v["production"],
                "idle": dict(v["idle"]),
                "waiting": dict(v["waiting"]),
            }
            for g, v in goods.items()
        }
        out.append(row)
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
