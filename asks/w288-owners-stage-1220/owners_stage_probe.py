"""W-288（小さく建てる、FM-85）: 命令なしの島で資本家階級（資産を持つ層）が飢えるわけを見る、読むだけの記録
（計算は変えない。切り替えと nomill の形は測りの台本 small_entry_probe.py・starve_probe.py と同じ）。

    python owners_stage_probe.py --arm on --scenario none --seed 1 --turns 300 --name os-on-none-s1

段ごとに、資本家階級の預金（hh:owners の預金の勘定）がどの仕訳でどれだけ動いたかを残す。元の段を呼んだ後で
島の仕訳と勘定を読むだけで、世界を書き換えない。

書く物: <name>.json（simulate --gate --out）と <name>.owners.jsonl.gz（ターン×島ごとに 1 行）:
  t, i: ターン・島
  p, gp: 資本家階級・一般の層の人数（ターンの終わり）
  m0: ターンの初めの資本家階級の預金。ms: 段 market・banking・accounts・entry_exit の後と終わり（end）の預金
  keep: ターンの終わりの暮らしの分（living_keep。出資の前に残す額）、fc: 資本家階級の人数分の 1 ターンの
        食べ物の額（food_cost）
  cap, fed, hun, short: 人数の上限（LB-42）・食べた割合（1000 分の 1）・飢えの蓄え・買えなかったわけ
  inc: 層の所得の記録の最後の値
  net: 段ごとの、資本家階級の預金に入った額 − 出た額（0 の段は書かない）
  flow: 「段|仕訳の種類」ごとの出入り（入りは +、出は −。0 は書かない）
  inj: 資本家階級の預金から出た出資（capital_injection）の行き先ごとの額「段|行き先」。行き先は施設の種類
       （小さく建てた施設は末尾に *）、firm（企業への増資）、bank（銀行）、そのほか
  small: 島の小さく建てた施設の数
"""

from __future__ import annotations

import gzip
import json
import sys
from types import MappingProxyType

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, simulate
from hakoniwa_core.defs import defs as defs_mod
from hakoniwa_core.economy import households as hh

OWNERS_ENTITY = "hh:owners"
DEPOSIT_PREFIX = OWNERS_ENTITY + "/deposit/"
SNAP = ("market", "banking", "accounts", "entry_exit")
PART = getattr(fac, "PART", "part")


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


def target_of(island, account):
    holder = account.split("/", 1)[0]
    if holder.startswith("fac:"):
        try:
            number = int(holder[4:])
        except ValueError:
            return holder
        for f in island.facilities:
            if f.id == number:
                return f.kind + ("*" if PART in f.ext else "")
        return "fac?"
    if holder.startswith("firm:"):
        return "firm"
    if holder.startswith("bank:"):
        return "bank"
    return holder.split(":", 1)[0]


def main(argv):
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    on = arm == "on"
    sink = gzip.open(f"{name}.owners.jsonl.gz", "wt", encoding="utf-8")
    original = simulate.load_game
    turn_state: dict[int, dict] = {}

    def load_game(path=None):
        game = original(path)
        game.config.raw["firms"]["small_entry"]["enabled"] = on
        patched = without_mills(game.defs.tables["start_island"])
        defs_mod.Defs.start_island = property(lambda self: patched)
        engine = game.engine
        run = engine.run_turn
        island_stage = engine._run_island_stage
        world_stage = engine._run_world_stage

        def after_stage(stage_name, world):
            for island in world.islands.values():
                st = turn_state.get(island.id)
                if st is None:
                    continue
                journal = island.journal
                for j in journal[st["mark"] :]:
                    inflow = j.debit.startswith(DEPOSIT_PREFIX)
                    outflow = j.credit.startswith(DEPOSIT_PREFIX)
                    if inflow == outflow:
                        continue
                    amount = j.amount if inflow else -j.amount
                    st["net"][stage_name] = st["net"].get(stage_name, 0) + amount
                    key = f"{stage_name}|{j.kind}"
                    st["flow"][key] = st["flow"].get(key, 0) + amount
                    if outflow and j.kind == "capital_injection":
                        k2 = f"{stage_name}|{target_of(island, j.debit)}"
                        st["inj"][k2] = st["inj"].get(k2, 0) + j.amount
                st["mark"] = len(journal)
                if stage_name in SNAP:
                    st["ms"][stage_name] = ledger.money(island, OWNERS_ENTITY)

        def run_island_stage(stage, world, turn):
            island_stage(stage, world, turn)
            after_stage(stage.name, world)

        def run_world_stage(stage, world, turn):
            world_stage(stage, world, turn)
            after_stage(stage.name, world)

        engine._run_island_stage = run_island_stage
        engine._run_world_stage = run_world_stage

        def run_turn(world):
            turn_state.clear()
            for island in world.islands.values():
                if island.has_economy and "owners" in island.economy.households:
                    turn_state[island.id] = {
                        "mark": 0,
                        "m0": ledger.money(island, OWNERS_ENTITY),
                        "ms": {},
                        "net": {},
                        "flow": {},
                        "inj": {},
                    }
            report = run(world)
            t = world.turn
            for island in world.islands.values():
                st = turn_state.get(island.id)
                if st is None or not island.has_economy:
                    continue
                h = island.economy.households.get("owners")
                if h is None:
                    continue
                general = island.economy.households.get("general") or {}
                income = h.get("income") or []
                st["ms"]["end"] = ledger.money(island, OWNERS_ENTITY)
                row = {
                    "t": t,
                    "i": island.id,
                    "p": h.get("persons", 0),
                    "gp": general.get("persons"),
                    "m0": st["m0"],
                    "ms": st["ms"],
                    "keep": hh.living_keep(island, game.defs, game.config),
                    "fc": hh.food_cost(island, game.defs, game.config, h.get("persons", 0)),
                    "cap": h.get("cap"),
                    "fed": h.get("fed"),
                    "hun": h.get("hunger"),
                    "short": h.get("food_short"),
                    "inc": income[-1] if income else None,
                    "net": {k: v for k, v in st["net"].items() if v},
                    "flow": {k: v for k, v in st["flow"].items() if v},
                    "inj": st["inj"],
                    "small": sum(1 for f in island.facilities if PART in f.ext),
                }
                sink.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            return report

        engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    sink.close()
    print("simulate", code)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
