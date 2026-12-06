"""輸入に頼る原料を多めに持つ（MK-49）と輸出の値段のならし（FX-98）の短い比べ（mk49-probe-1206。W-331）。数えるだけ。
版はパッチ無し（台本が config の raw を書き換える）。arm: off＝両方切、stock＝MK-49 だけ入、both＝MK-49 と FX-98 を入。

    python mk_probe.py --arm off|stock|both --scenario small --seed 1 --turns 300 --name fx-on-small-s1

島ごと・ターンごとの失業と実質 GDP、原料が手に入らず止まった施設（input:財）の数、石炭・鋼鉄・燃料・化学品・原油の島の値段を残す。
"""
import json, os, sys
from collections import Counter
from hakoniwa_core import simulate
arm = sys.argv[sys.argv.index("--arm")+1]; name = sys.argv[sys.argv.index("--name")+1]
args=[]; skip=False
for a in sys.argv[1:]:
    if skip: skip=False; continue
    if a in ("--arm","--name"): skip=True; continue
    args.append(a)
orig = simulate.load_game
out = {"u": {}, "stops": Counter(), "real": {}, "price": {}}
def load_game(path=None):
    g = orig(path)
    g.config.raw["trade"]["export_price_smoothing"]["enabled"] = arm in ("on", "both")
    g.config.raw["market"]["import_input_stock"]["enabled"] = arm in ("stock", "both")
    run = g.engine.run_turn
    def run_turn(world):
        r = run(world); t = world.turn
        for isl in world.islands.values():
            if not isl.has_economy: continue
            s = isl.stats
            out["u"].setdefault(str(isl.id), []).append(s.get("unemployment") or 0)
            cpi = s.get("cpi") or 0
            out["real"].setdefault(str(isl.id), []).append((s.get("gdp") or 0) * 100 / cpi if cpi else 0)
            for f in isl.facilities:
                if f.built and f.operating_rate <= 0 and (f.status or "").startswith("input:"):
                    out["stops"][f.status] += 1
            for m in isl.markets:
                if m.good in ("coal", "steel", "fuel", "chemicals", "crude_oil"):
                    out["price"].setdefault(f"{isl.id}:{m.good}", []).append(m.price)
        return r
    g.engine.run_turn = run_turn
    return g
simulate.load_game = load_game
code = simulate.main(args + ["--gate", "--out", f"{name}.json"])
json.dump(out, open(f"{name}.dflt.json", "w"))
sys.exit(0 if os.path.exists(f"{name}.json") else (code or 1))
