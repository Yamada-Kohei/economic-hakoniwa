"""W-288 の 4 版の測り w288-small-entry4-1220 で、入の飢えで亡くなった人が 506 → 2,039 に増えたわけを見る、読むだけの
記録（計算は変えない）。多かった 3 組（none 種 2・open 種 2・small 種 1）を、切／入／入＋W-238 の 2 版で回す。

- 切: 小さく建てる（firms.small_entry.enabled）切、W-238 の 3 つ（loans.pledge_keep_food・
  household.food_within_budget・power.owners_keep_food）切。測りの切の側と同じ世界。
- 入: 小さく建てる入、W-238 の 3 つ切。測りの入の側と同じ世界。
- 入238: 小さく建てる入、W-238 の 3 つ入（W-238 の 2 版の直しで消える形かを見る）。

形は測りと同じ nomill（建国の施設の表から繊維工場と綿の作り方の農場を除く。測りの台本 small_entry_probe.py と同じ
作り）。

書く物: <name>.json（simulate --gate --out）、<name>.starve.json（層ごとの合計）、<name>.rows.jsonl.gz（層が食べきれ
なかったか飢えで亡くなった島×ターンだけ 1 行）:
  t, i, eco: ターン・島・経済の体制（market・mixed・planned）
  layer, p: 層・人数（ターンの終わり）
  food, short, starved: 島の統計 layer.<層>.food・層の買えなかったわけ（food_short）・layer.<層>.starved
  fed0, hun0: ターンの初めの食べた割合（1000 が全部）と飢えの蓄え（このターンに飢えた家計の買い方になるか）
  m0, ap, ay, am: 層の預金の、ターンの初め・生産の段の後（電気代）・賃金の段の後（賃金・支え合い）・市場の段の後
  fc0: ターンの初めの値段で、層の人数分の 1 ターンの食べ物の額（いちばん安い食べ物、税と運賃込み）

    python starve_probe.py --arm off|on|on238 --scenario none --seed 2 --turns 300 --name sv-on-none-s2
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from types import MappingProxyType

from hakoniwa_core import ledger, simulate
from hakoniwa_core.defs import defs as defs_mod
from hakoniwa_core.economy import household
from hakoniwa_core.economy import households as hh

LAYERS = ("owners", "general", "jobless", "engineers")
SNAP = {"production": "ap", "payroll": "ay", "market": "am"}


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def add(d: dict, key, value) -> None:
    d[key] = d.get(key, 0) + value


def without_mills(table):
    """建国の施設の表から、繊維工場と綿の作り方の農場を除く（測りの台本と同じ）。"""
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


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    small = arm in ("on", "on238")
    w238 = arm == "on238"
    out: dict = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "starved": 0,
        "starved_by": {},  # 層 → 飢えで亡くなった人
        "short_by": {},  # 層 → 食べきれなかった島×ターン
        "money_by": {},  # 層 → そのうち買えなかったわけがお金
    }
    sink = gzip.open(f"{name}.rows.jsonl.gz", "wt", encoding="utf-8")
    state: dict[int, dict] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        raw = game.config.raw
        raw["firms"]["small_entry"]["enabled"] = small
        raw["loans"]["pledge_keep_food"] = w238
        raw["household"]["food_within_budget"] = w238
        raw["power"]["owners_keep_food"] = w238
        patched = without_mills(game.defs.tables["start_island"])
        defs_mod.Defs.start_island = property(lambda self: patched)
        defs, config = game.defs, game.config
        engine = game.engine
        run = engine.run_turn
        island_stage = engine._run_island_stage
        world_stage = engine._run_world_stage

        def snap(stage_name, world):
            key = SNAP.get(stage_name)
            if key is None:
                return
            for island in world.islands.values():
                st = state.get(island.id)
                if st is None:
                    continue
                for layer in st["layers"]:
                    st["layers"][layer][key] = ledger.money(island, household(layer))

        def run_island_stage(stage, world, turn):
            island_stage(stage, world, turn)
            snap(stage.name, world)

        def run_world_stage(stage, world, turn):
            world_stage(stage, world, turn)
            snap(stage.name, world)

        engine._run_island_stage = run_island_stage
        engine._run_world_stage = run_world_stage

        def run_turn(world):
            state.clear()
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                layers = {}
                for layer in LAYERS:
                    h = island.economy.households.get(layer)
                    if h is None or h.get("persons", 0) <= 0:
                        continue
                    layers[layer] = {
                        "m0": ledger.money(island, household(layer)),
                        "fed0": h.get("fed"),
                        "hun0": h.get("hunger"),
                        "fc0": hh.food_cost(island, defs, config, h["persons"]),
                    }
                state[island.id] = {"layers": layers}
            report = run(world)
            out["turns"] += 1
            t = world.turn
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                out["starved"] += int(s.get("population.starved", 0) or 0)
                st = state.get(island.id, {"layers": {}})
                for layer in LAYERS:
                    h = island.economy.households.get(layer)
                    if h is None:
                        continue
                    starved = int(s.get(f"layer.{layer}.starved", 0) or 0)
                    food = s.get(f"layer.{layer}.food")
                    add(out["starved_by"], layer, starved)
                    short = food is not None and food < 0.99
                    if short:
                        add(out["short_by"], layer, 1)
                        if h.get("food_short") == "money":
                            add(out["money_by"], layer, 1)
                    if not short and starved <= 0:
                        continue
                    pre = st["layers"].get(layer, {})
                    row = {
                        "t": t,
                        "i": island.id,
                        "eco": island.regime.get("economy"),
                        "layer": layer,
                        "p": h.get("persons", 0),
                        "food": food,
                        "short": h.get("food_short"),
                        "starved": starved,
                        **pre,
                    }
                    sink.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            return report

        engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    sink.close()
    with open(f"{name}.starve.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, json.dumps({k: out[k] for k in ("starved", "starved_by")}, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    ok = all(os.path.exists(f"{name}{x}") for x in (".json", ".starve.json", ".rows.jsonl.gz"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
