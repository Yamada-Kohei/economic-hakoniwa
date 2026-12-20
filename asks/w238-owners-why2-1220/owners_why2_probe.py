"""W-238 の残り（2 版: BK-58・MK-55 の 2 版・LB-50）: 入でも資本家階級がお金で食べきれなかった島×ターンのわけを
分ける、読むだけの記録（計算は変えない）。1 回目の記録だけの回し w238-owners-why-1220 の台本 owners_why_probe.py に、
LB-50 の切り替え（power.owners_keep_food）と、市場の段の直前の預金（pre）・LB-50 で残した額（pk）を足した物。
切り替えと形は測り w238-keep-food2-1220 の台本 keep_food2_probe.py と同じ（入 = loans.pledge_keep_food・
household.food_within_budget・power.owners_keep_food を 3 つとも入。建国の施設の表はそのまま）。

    python owners_why2_probe.py --arm on --scenario none --seed 1 --turns 300 --name ow2-on-none-s1

段ごとに、資本家階級の預金（hh:owners の預金の勘定）がどの仕訳でどれだけ動いたかを残す（W-288 の記録だけの回し
w288-owners-stage-1220 の台本 owners_stage_probe.py と同じ読み方）。元の段を呼んだ後で島の仕訳と勘定を読むだけで、
世界を書き換えない。

書く物: <name>.json（simulate --gate --out）と <name>.owners.jsonl.gz（ターン×島ごとに 1 行）:
  t, i: ターン・島
  p, gp: 資本家階級・一般の層の人数（ターンの終わり）
  m0: ターンの初めの資本家階級の預金。pre: 市場の段の直前の預金。ms: 段 market・banking・accounts・entry_exit の
        後と終わり（end）の預金
  keep: ターンの終わりの暮らしの分（living_keep。出資の前に残す額）、fc: 資本家階級の人数分の 1 ターンの
        食べ物の額（food_cost）
  cap, fed, hun, short: 人数の上限（LB-42）・食べた割合（層の状態）・飢えの蓄え・買えなかったわけ
  food, starved: 島の統計 layer.owners.food（測りが「食べきれなかった」に使う値）・layer.owners.starved
  inc: 層の所得の記録の最後の値
  kept: このターンに BK-58 で残した額（島の統計 loans.pledge_food_kept）、wo: 貸し倒れ（loans.write_off）
  pk: このターンに LB-50 が電気代の前に残した額（島の統計 power.owners_keep_food）
  pl, arr: ターンの終わりの資本家階級の株担保の借入の残高の和と、遅れの回数の一番大きい物。debt: 資本家階級の
        借入の残高の和（住宅ローンを含む）
  net: 段ごとの、資本家階級の預金に入った額 − 出た額（0 の段は書かない）
  flow: 「段|仕訳の種類」ごとの出入り（入りは +、出は −。0 は書かない）
  inj: 資本家階級の預金から出た出資（capital_injection）の行き先ごとの額「段|行き先」
"""

from __future__ import annotations

import gzip
import json
import os
import sys

from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import banks
from hakoniwa_core.economy import households as hh

OWNERS_ENTITY = "hh:owners"
DEPOSIT_PREFIX = OWNERS_ENTITY + "/deposit/"
SNAP = ("market", "banking", "accounts", "entry_exit")


def take(argv, flag, default=None):
    if flag not in argv:
        return default, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def target_of(island, account):
    holder = account.split("/", 1)[0]
    if holder.startswith("fac:"):
        try:
            number = int(holder[4:])
        except ValueError:
            return holder
        for f in island.facilities:
            if f.id == number:
                return f.kind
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
        game.config.raw["loans"]["pledge_keep_food"] = on
        game.config.raw["household"]["food_within_budget"] = on
        game.config.raw["power"]["owners_keep_food"] = on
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

        def before_stage(stage_name, world):
            if stage_name != "market":
                return
            for island in world.islands.values():
                st = turn_state.get(island.id)
                if st is not None:
                    st["pre"] = ledger.money(island, OWNERS_ENTITY)

        def run_island_stage(stage, world, turn):
            before_stage(stage.name, world)
            island_stage(stage, world, turn)
            after_stage(stage.name, world)

        def run_world_stage(stage, world, turn):
            before_stage(stage.name, world)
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
                s = island.stats
                st["ms"]["end"] = ledger.money(island, OWNERS_ENTITY)
                pledges = [
                    loan
                    for loan in banks.loans_by_borrower(island, OWNERS_ENTITY)
                    if loan.purpose == banks.PLEDGE
                ]
                row = {
                    "t": t,
                    "i": island.id,
                    "p": h.get("persons", 0),
                    "gp": general.get("persons"),
                    "m0": st["m0"],
                    "pre": st.get("pre"),
                    "ms": st["ms"],
                    "keep": hh.living_keep(island, game.defs, game.config),
                    "fc": hh.food_cost(island, game.defs, game.config, h.get("persons", 0)),
                    "cap": h.get("cap"),
                    "fed": h.get("fed"),
                    "hun": h.get("hunger"),
                    "short": h.get("food_short"),
                    "food": s.get("layer.owners.food"),
                    "starved": int(s.get("layer.owners.starved", 0) or 0),
                    "inc": income[-1] if income else None,
                    "kept": int(s.get("loans.pledge_food_kept", 0) or 0),
                    "wo": int(s.get("loans.write_off", 0) or 0),
                    "pk": int(s.get("power.owners_keep_food", 0) or 0),
                    "pl": sum(banks.outstanding(island, loan) for loan in pledges),
                    "arr": max((loan.arrears for loan in pledges), default=0),
                    "debt": banks.debt_of(island, OWNERS_ENTITY),
                    "net": {k: v for k, v in st["net"].items() if v},
                    "flow": {k: v for k, v in st["flow"].items() if v},
                    "inj": st["inj"],
                }
                sink.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            return report

        engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    sink.close()
    print("simulate の戻り値", code)
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.owners.jsonl.gz") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
