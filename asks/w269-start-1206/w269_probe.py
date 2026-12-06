"""W-269 の今（12-06）。--arm merch は海外の商人に衣料を足す（foreign_merchant.goods に clothing）、start は建国の初めの施設に繊維工場と綿の農場を足す、both は両方: 衣料の持ち物の充足率（持つ量 ÷ 人数×目安）と値段の倍率、島の繊維工場・綿の農場、
衣料と綿花の輸入の why を数える。読むだけ。使い方: python w269_now.py <場面> <種> <ターン>"""
import collections, json, os, statistics as st, sys
sys.path.insert(0, os.getcwd())  # 作業ツリーの直下で回る
from hakoniwa_core import measure, nature
from hakoniwa_core.game import load_game
from hakoniwa_core.gate import Recorder
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.trade import traders, traders_of
from hakoniwa_core.economy import needs

import argparse, os
ap = argparse.ArgumentParser()
ap.add_argument("--arm", choices=["off", "merch", "start", "both"], required=True)
ap.add_argument("--scenario", required=True)
ap.add_argument("--seed", type=int, required=True)
ap.add_argument("--turns", type=int, required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
scen, seed, turns = a.scenario, a.seed, a.turns
if a.arm in ("merch", "both"):
    os.environ["W269_OVERRIDE"] = "merchant_add=clothing"
if a.arm in ("start", "both"):
    # 案 B: 建国の初めの施設に、繊維工場 1 つと綿の農場（綿の採れる島だけ、要る分。fit inputs）を足す
    # （start_island.yaml の lumber_camp の次に 2 行足すのと同じ。本体のファイルは変えない）
    import copy
    from hakoniwa_core import founding as _fd
    _orig_start = _fd.start_of
    def _start_of(defs, regime):
        st0 = dict(_orig_start(defs, regime))  # 上の段だけ写す（中は読むだけ）
        items = list(st0["facilities"])
        at = next(n for n, it in enumerate(items) if it["kind"] == "lumber_camp") + 1
        items[at:at] = [{"kind": "textile_mill"}, {"kind": "farm", "recipe": "cotton", "fit": "inputs", "min": 0, "max": 3}]
        st0["facilities"] = items
        return st0
    _fd.start_of = _start_of
G, MILL, RAW = "clothing", "textile_mill", "cotton"
sc = measure.SCENARIOS[scen]
game = load_game(None)
D, C = game.defs, game.config
import os
for kv in filter(None, os.environ.get("W269_OVERRIDE", "").split(";")):
    k, v = kv.split("=")
    if k == "merchant_add":
        C.raw["foreign_merchant"]["goods"] = list(C.raw["foreign_merchant"]["goods"]) + v.split(",")
    elif k.startswith("fxp."):
        import hakoniwa_core.trade as _t, hakoniwa_core.modules.trade as _mt, hakoniwa_core.economy.export_plan as _ep
        _orig = _t.fx_priority
        _g, _r = k[4:], int(v)
        def _fxp(defs, good, _orig=_orig, _g=_g, _r=_r):
            return _r if good == _g else _orig(defs, good)
        _t.fx_priority = _mt.fx_priority = _ep.fx_priority = _fxp
world = generate_world(seed, sc.islands, C, D)
rec = Recorder(world, D, C)
p0 = {}
why_c = collections.Counter(); why_r = collections.Counter()
why_c_short = collections.Counter(); why_r_short = collections.Counter()
rows = {}
econ = {}
cpi0 = {}
mill_status = collections.Counter()
for _ in range(turns):
    measure.queue_scenario_orders(world, sc, D, C)
    game.engine.run_turn(world)
    rec.record(world)
    t = world.turn
    for i, isl in world.islands.items():
        if not isl.has_economy:
            continue
        price = isl.economy.prices.get(G, 0)
        p0.setdefault(i, price or 1)
        held = full = 0
        for layer, h in isl.economy.households.items():
            if h.get("persons", 0) <= 0:
                continue
            held += needs.clothes_held(C, h, G)
            full += h["persons"] * needs.target_of(C, G) * 1000
        fill = held / full if full else 1.0
        mills = [f for f in isl.facilities if f.kind == MILL]
        from hakoniwa_core.facilities import crop_of
        farms_cotton = [f for f in isl.facilities if f.built and f.recipe in D.facilities[f.kind].get("recipes", {}) and RAW in crop_of(D, f.kind, f.recipe)]
        wc, wr = [], []
        for f in traders_of(isl, C):
            gs = traders.goods_of(f)
            it = gs.get(G)
            if it and it.get("dir") == "m" and it.get("m", 0) > 0:
                wc.append(it.get("why") or "ok")
            ct = gs.get(RAW)
            if ct and ct.get("dir") == "m" and ct.get("m", 0) > 0:
                wr.append(ct.get("why") or "ok")
        short = fill < 0.6
        for w in wc:
            why_c[w] += 1
            if short: why_c_short[w] += 1
        for w in wr:
            why_r[w] += 1
            if short: why_r_short[w] += 1
        if short and t >= 24:
            for f in mills:
                if f.built:
                    mill_status[(f.owner if f.owner in ("state",) else "private") + ":" + (f.status or "ok").split(":")[0] + (":run" if f.operating_rate > 0 else ":idle")] += 1
        st_ = isl.stats
        gdp_ = st_.get("gdp", 0) or 0
        fin = sum(v for k, v in st_.items() if k.startswith("fiscal.in."))
        fout = sum(v for k, v in st_.items() if k.startswith("fiscal.out."))
        cpi0.setdefault(i, st_.get("cpi", 100) or 100)
        econ.setdefault(t, []).append(dict(gdp=gdp_, unemp=st_.get("unemployment", 0) or 0,
            merch=(st_.get("trade.merchant", 0) or 0) / gdp_ if gdp_ else 0,
            fiscal=(fin - fout) / gdp_ if gdp_ else 0, cpi=(st_.get("cpi", 100) or 100) / cpi0[i]))
        rows.setdefault(i, {})[t] = dict(fill=round(fill, 3), pr=round(price / p0[i], 2),
            mills=sum(1 for f in mills if f.built), mill_run=sum(1 for f in mills if f.built and f.operating_rate > 0),
            sites=sum(1 for f in mills if not f.built), cotton_farms=len(farms_cotton))
out = {"override": os.environ.get("W269_OVERRIDE",""), "run": f"{scen}-s{seed}-t{turns}", "by_turn": {}, "islands_end": {}}
for t in sorted({t for r in rows.values() for t in r}):
    if t % 6 and t != turns:
        continue
    vals = [r[t] for r in rows.values() if t in r]
    fills = [v["fill"] for v in vals]
    out["by_turn"][t] = dict(median_fill=round(st.median(fills), 3), under60=sum(f < 0.6 for f in fills),
        under30=sum(f < 0.3 for f in fills), n=len(fills), price_x4=sum(v["pr"] > 4 for v in vals),
        gdp_sum=sum(e["gdp"] for e in econ[t]), unemp_med=round(st.median(e["unemp"] for e in econ[t]), 4),
        merch_share_med=round(st.median(e["merch"] for e in econ[t]), 4), fiscal_med=round(st.median(e["fiscal"] for e in econ[t]), 4),
        cpi_med=round(st.median(e["cpi"] for e in econ[t]), 3),
        with_mill=sum(v["mills"] > 0 for v in vals), mill_running=sum(v["mill_run"] > 0 for v in vals), cotton=sum(v["cotton_farms"] > 0 for v in vals))
for i, r in rows.items():
    isl = world.islands[i]
    v = r[max(r)]
    out["islands_end"][i] = dict(regime=isl.regime.get("economy"), climate=nature.climate_of(isl), **v)
out["import_why_clothing"] = dict(why_c); out["import_why_clothing_short"] = dict(why_c_short)
out["import_why_cotton"] = dict(why_r); out["import_why_cotton_short"] = dict(why_r_short)
out["mill_status_short"] = dict(mill_status)
out["arm"] = a.arm
with open(a.out, "w", encoding="utf-8") as fh:
    json.dump(out, fh, ensure_ascii=False)
sys.exit(0)
