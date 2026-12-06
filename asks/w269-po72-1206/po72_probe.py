"""W-269・PO-72（PR #837）の測り: 建国の繊維工場（綿の採れる島は綿と綿の農場、寒い島は化学繊維）の
入と切を 300 ターンで比べる。読むだけ（計算は変えない）。切は台本の中で建国の初めの施設から
繊維工場と綿の農場を外す（main と同じ中身）。

使い方: python po72_probe.py --arm off|on --scenario plan --seed 1 --turns 300 --out x.json
数えるもの（会議 #8492 の確かめ）: 衣料の充足率（家計の持つ衣料 ÷ 人数×目安）の中央値と、寒い島・
計画経済の島の最低、6 割未満の島×ターン（1〜60・1〜120・121〜300）、寒い島の 6 割未満の続く最長、
繊維工場の数・動いている数・消えた数（倒産・撤去）と体制別、綿と化学品の在庫（施設と国の倉庫）、
GDP の合計、失業の中央値、財政の収支÷GDP（1〜60 の合計）、物価。
"""
import argparse
import collections
import json
import os
import statistics as st
import sys

sys.path.insert(0, os.getcwd())  # 作業ツリーの直下で回る

from hakoniwa_core import founding as fd  # noqa: E402
from hakoniwa_core import measure, nature, stock  # noqa: E402
from hakoniwa_core.economy import needs  # noqa: E402
from hakoniwa_core.game import load_game  # noqa: E402
from hakoniwa_core.state.generate import generate_world  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--arm", choices=["off", "on"], required=True)
ap.add_argument("--scenario", required=True)
ap.add_argument("--seed", type=int, required=True)
ap.add_argument("--turns", type=int, required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()

if a.arm == "off":
    _orig = fd.start_of

    def _start_of(defs, regime):
        s0 = dict(_orig(defs, regime))
        s0["facilities"] = [
            it for it in s0["facilities"]
            if it["kind"] != "textile_mill" and not (it["kind"] == "farm" and it.get("recipe") == "cotton")
        ]
        return s0

    fd.start_of = _start_of

G, MILL = "clothing", "textile_mill"
sc = measure.SCENARIOS[a.scenario]
game = load_game(None)
D, C = game.defs, game.config
world = generate_world(a.seed, sc.islands, C, D)

mill_ids = collections.defaultdict(set)
vanished = collections.Counter()  # 体制 → 消えた繊維工場
under = collections.Counter()  # 期間 → 6 割未満の島×ターン
cold_run = collections.defaultdict(int)
cold_longest = collections.defaultdict(int)
fiscal_sum = collections.defaultdict(float)
gdp_sum5 = collections.defaultdict(float)
unemp5 = []
cpi0 = {}
by_turn = {}
for _ in range(a.turns):
    measure.queue_scenario_orders(world, sc, D, C)
    game.engine.run_turn(world)
    t = world.turn
    fills, cold, planned, gdp, unemp, cpi = [], [], [], 0, [], []
    mills = run = 0
    stocks = collections.Counter()
    regime_mills = collections.Counter()
    for i, isl in world.islands.items():
        if not isl.has_economy:
            continue
        regime = isl.regime.get("economy")
        climate = nature.climate_of(isl)
        held = full = 0
        for h in isl.economy.households.values():
            if h.get("persons", 0) > 0:
                held += needs.clothes_held(C, h, G)
                full += h["persons"] * needs.target_of(C, G) * 1000
        fill = held / full if full else 1.0
        fills.append(fill)
        if climate == "cold":
            cold.append(fill)
            cold_run[i] = cold_run[i] + 1 if fill < 0.6 else 0
            cold_longest[i] = max(cold_longest[i], cold_run[i])
        if regime == "planned":
            planned.append(fill)
        if fill < 0.6:
            under["t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"] += 1
        now = {f.id for f in isl.facilities if f.kind == MILL}
        vanished[regime] += len(mill_ids[i] - now)
        mill_ids[i] = now
        for f in isl.facilities:
            if f.kind == MILL and f.built:
                mills += 1
                regime_mills[regime] += 1
                run += 1 if f.operating_rate > 0 else 0
            for g in ("cotton", "chemicals"):
                if f.kind == MILL:
                    stocks[g] += stock.total(f.stock, g)
        for g in ("cotton", "chemicals"):
            stocks["wh_" + g] += stock.total(isl.warehouse, g)
        s = isl.stats
        g_ = s.get("gdp", 0) or 0
        gdp += g_
        unemp.append(s.get("unemployment", 0) or 0)
        cpi0.setdefault(i, s.get("cpi", 100) or 100)
        cpi.append((s.get("cpi", 100) or 100) / cpi0[i])
        if t <= 60:
            fin = sum(v for k, v in s.items() if k.startswith("fiscal.in."))
            fout = sum(v for k, v in s.items() if k.startswith("fiscal.out."))
            fiscal_sum[i] += fin - fout
            gdp_sum5[i] += g_
    if t <= 60:
        unemp5.append(st.median(unemp))
    if t % 6 == 0 or t == a.turns:
        by_turn[t] = {
            "median_fill": round(st.median(fills), 3),
            "under60": sum(f < 0.6 for f in fills),
            "cold_min": round(min(cold), 3) if cold else None,
            "cold_median": round(st.median(cold), 3) if cold else None,
            "planned_min": round(min(planned), 3) if planned else None,
            "planned_median": round(st.median(planned), 3) if planned else None,
            "mills": mills,
            "mills_running": run,
            "mills_by_regime": dict(regime_mills),
            "stock_milli": dict(stocks),
            "gdp_sum": gdp,
            "unemp_median": round(st.median(unemp), 4),
            "cpi_median": round(st.median(cpi), 3),
        }
out = {
    "run": f"{a.arm}-{a.scenario}-s{a.seed}-t{a.turns}",
    "arm": a.arm,
    "under60_island_turns": dict(under),
    "cold_longest_under60": sorted(cold_longest.values(), reverse=True)[:10],
    "mills_vanished_by_regime": dict(vanished),
    "fiscal_over_gdp_t1_60_median": round(
        st.median(fiscal_sum[i] / gdp_sum5[i] for i in fiscal_sum if gdp_sum5[i]), 4
    ) if fiscal_sum else None,
    "unemp_t1_60_mean_of_medians": round(st.mean(unemp5), 4) if unemp5 else None,
    "by_turn": by_turn,
}
with open(a.out, "w", encoding="utf-8") as fh:
    json.dump(out, fh, ensure_ascii=False)
sys.exit(0)
