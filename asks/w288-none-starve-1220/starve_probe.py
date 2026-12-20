"""W-288（小さく建てる、FM-85）の切／入で、命令なしの島に飢えで亡くなる人が出るわけを見る、読むだけの
記録（計算は変えない。切り替えと nomill の形は測りの台本 small_entry_probe.py と同じ）。

    python starve_probe.py --arm on --scenario none --seed 1 --turns 300 --name sv-on-none-s1

書く物: <name>.json（simulate の --out。崩れの判定つき）と <name>.starve.json:
- hunger: 飢えの蓄えのある層がいた島×ターンの [ターン, 島, 一番大きい蓄え, 食べた割合の一番低い層の値, わけ]
- events: 飢えで亡くなった人の出た島×ターンの詳しい記録（層ごとの亡くなった人・蓄え・食べた割合・わけ、
  食料の市場、食料を作る施設の状態ごとの数（状態|動いているか）、島の小さな施設）
- before: 島で初めて亡くなった人が出た前の 6 ターンの食料の市場
- islands: 島ごとの亡くなった人の合計・最初と最後のターン・小さな施設の参入と閉鎖と倒産のログの数
"""

from __future__ import annotations

import json
import sys
from collections import deque
from types import MappingProxyType

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.defs import defs as defs_mod

FOODS = ("food", "grain", "meat", "fish")
FOOD_KINDS = ("farm", "ranch", "fishing_port", "food_factory")
LOGS = ("private_entry_small", "facility_closing", "facility_bankrupt")


def take(argv, flag, default=None):
    if flag not in argv:
        return default, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def without_mills(table):
    out = {}
    for name, entry in table.items():
        e = dict(entry)
        e["facilities"] = tuple(
            f
            for f in entry["facilities"]
            if not (f["kind"] == "textile_mill" or (f["kind"] == "farm" and f.get("recipe") == "cotton"))
        )
        out[name] = MappingProxyType(e)
    return MappingProxyType(out)


def market_rows(island):
    out = {}
    for m in island.markets:
        if m.good in FOODS:
            out[m.good] = [m.demand, m.supply, m.volume, m.price, m.sellers]
    return out


def main(argv):
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    on = arm == "on"
    out = {"arm": arm, "args": rest, "hunger": [], "events": [], "before": {}, "islands": {}}
    recent: dict[int, deque] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["firms"]["small_entry"]["enabled"] = on
        patched = without_mills(game.defs.tables["start_island"])
        defs_mod.Defs.start_island = property(lambda self: patched)
        run = game.engine.run_turn

        def run_turn(world):
            report = run(world)
            t = world.turn
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                key = str(island.id)
                row = out["islands"].setdefault(
                    key, {"starved": 0, "first": None, "last": None, "logs": {}}
                )
                for e in island.log:
                    if e.kind in LOGS:
                        k = f"{e.kind}|{e.args.get('facility', '')}"
                        row["logs"][k] = row["logs"].get(k, 0) + 1
                markets = market_rows(island)
                buf = recent.setdefault(island.id, deque(maxlen=6))
                households = island.economy.households
                worst = 0.0
                low_fed = None
                reason = None
                for lname, h in sorted(households.items()):
                    hunger = h.get("hunger", 0) or 0
                    if hunger > worst:
                        worst = hunger
                        reason = h.get("food_short")
                    fed = h.get("fed")
                    if hunger and fed is not None and (low_fed is None or fed < low_fed):
                        low_fed = fed
                if worst > 0:
                    out["hunger"].append([t, island.id, round(worst, 3), low_fed, reason])
                starved = island.stats.get("population.starved", 0) or 0
                if starved > 0:
                    if row["first"] is None:
                        row["first"] = t
                        out["before"][key] = list(buf)
                    row["last"] = t
                    row["starved"] += starved
                    layers = {
                        lname: {
                            "starved": island.stats.get(f"layer.{lname}.starved", 0),
                            "hunger": h.get("hunger"),
                            "fed": h.get("fed"),
                            "short": h.get("food_short"),
                            "persons": h.get("persons"),
                        }
                        for lname, h in sorted(households.items())
                        if h.get("hunger")
                    }
                    makers = {}
                    small = {}
                    for f in island.facilities:
                        if f.kind in FOOD_KINDS and f.built:
                            k = f"{f.kind}|{f.recipe}"
                            c = makers.setdefault(k, {})
                            st = f"{f.status or '-'}|{'run' if f.operating_rate > 0 else 'idle'}"
                            c[st] = c.get(st, 0) + 1
                        if fac.PART in f.ext and f.built:
                            small[f.kind] = small.get(f.kind, 0) + 1
                    out["events"].append(
                        {
                            "t": t,
                            "i": island.id,
                            "econ": island.regime.get("economy"),
                            "starved": starved,
                            "layers": layers,
                            "markets": markets,
                            "food_makers": makers,
                            "small": small,
                        }
                    )
                buf.append([t, markets])
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.starve.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate", code)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
