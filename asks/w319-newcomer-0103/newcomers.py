"""newcomers.py <場面> <種> <出力.json.gz> [--at 300] [--turns 96] [--new 6] [--modes wage,mid,level,level*1.3] [--islands N]

新しい国の初めの為替（台帳 W-319）の調べ。計算のコードは変えない（初めのレートを決める関数 fx.initial_rate だけを、この台本の中で差し替える）。
1. 場面を --at ターンまで回して控えを作る。標準の計画では、貿易圏を作る（＝決済通貨を出す）のが人口の一番多い国で、ほとんどの世界で計画経済の国になる。計画経済の国では賃金の比と値段の比が
   ほぼ同じで、決め方の違いが出ないので、圏を作る命令だけを、貿易を始めた市場か混合経済の国のうち人口の一番多い国へ移す
2. 決め方ごとに、同じ控えから、同じ 6 つの新しい国（市場・混合・計画が 2 つずつ。土地・資源・首都も同じ）を建てて --turns ターン回す
決め方: wage（今の決まり: 平均賃金の比 w）・level（物価の高さの比 l。建国の時の値段を 1 とした今の物価 `stats.price_level` の比）・mid（√(w×l)）・level*k（l の k 倍。自国の通貨が、物価の比よりその分だけ安い）
"""
import argparse, gzip, json, math, os, random, time
from hakoniwa_core import founding, measure, simulate, trade
from hakoniwa_core.economy import stats
from hakoniwa_core.state import generate
from hakoniwa_core.trade import blocs, fx
from hakoniwa_core.units import BASIS

a = argparse.ArgumentParser(); a.add_argument("scene"); a.add_argument("seed"); a.add_argument("out"); a.add_argument("--at", type=int, default=300)
a.add_argument("--turns", type=int, default=96); a.add_argument("--new", type=int, default=6); a.add_argument("--modes", default="wage,mid,level,level*1.3"); a.add_argument("--islands"); a = a.parse_args()
game = simulate.load_game(); defs, cfg = game.defs, game.config; scenario = measure.SCENARIOS[a.scene]
first = fx.initial_rate; t0 = time.time(); queue = measure.queue_scenario_orders


def queue_orders(world, *rest):
    """標準の計画の命令を並べ、計画経済の国が圏を作る命令だけを、市場か混合経済の国へ移す。"""
    queue(world, *rest)
    for i in world.islands.values():
        for o in [o for o in i.orders if o.kind == "create_bloc" and i.regime.get("economy") == "planned"]:
            i.orders.remove(o)
            ready = [j for j in world.islands.values() if j.has_economy and trade.started(j) and j.regime.get("economy") != "planned"]
            if ready: measure.queue_orders(max(ready, key=lambda j: (sum(t.population for t in j.tiles), -j.id)), [("create_bloc", dict(o.payload))])


measure.queue_scenario_orders = queue_orders
save = os.path.join(os.path.dirname(os.path.abspath(a.out)), f"base-{a.scene}-s{a.seed}.json.gz")
if not os.path.exists(save):
    simulate.main(["--scenario", a.scene, "--seed", a.seed, "--turns", str(a.at), "--save", save] + (["--islands", a.islands] if a.islands else []))
TRADED = {g for g, d in defs.goods.items() if d.get("freight_weight")}
KEYS = ("population", "unemployment", "gdp", "cpi", "treasury", "debt", "fx.swap.borrowed", "fx.reserves", "fx.holdings", "trade.exports", "trade.imports", "trade.merchant_sold", "trade.unpaid", "bop.current", "bop.goods",
        "food.ratio", "power.shortage", "firms.private", "firms.cash", "firms.support", "loans", "loans.arrears", "happiness", "wage.real", "layer.general.income", "gdp.spend.households", "migration.left", "migration.arrived", "ships", "banks")
EV = ("bankruptcy", "bankrupt", "clos", "bank_failed", "default", "facility_stopped_input", "swap", "intervention", "no_currency")


def found(world):
    """同じ種なら同じ国を建てる（建てる場所は、島の無い区画）。"""
    rng = random.Random(f"w319:{a.scene}:{a.seed}"); ids = list(world.islands); new = []
    grid = max(generate.world_grid_size(len(ids) + a.new, cfg), 1 + max(max(i.wx, i.wy) for i in world.islands.values()))
    free = sorted((x, y) for y in range(grid) for x in range(grid) if (x, y) not in {(i.wx, i.wy) for i in world.islands.values()})
    cells = rng.sample(free, a.new); axes = defs.regime_axes()["economy"]
    for k, (wx, wy) in enumerate(cells):
        land = generate.generate_land(rng, cfg.get("island.size"), cfg.get("island.land_min"), cfg.get("island.land_max"))
        plan = generate.random_plan(rng, f"新しい国{k + 1}", cfg, defs, land, {"economy": axes[k % len(axes)]})
        number = max(world.islands) + 1
        isl = founding.found_island(defs, cfg, plan, number, wx, wy, turn=world.turn, climate=generate.zone_of(wy, grid, cfg))
        founding.open_for_business(isl, defs, cfg, world.turn); world.islands[number] = isl; new.append(number)
    return new


def run(mode):
    world = simulate.load_snapshot(save); world = world[0] if isinstance(world, tuple) else world
    old = list(world.islands); baskets = {}; seen = {}

    def note():
        for i in world.islands.values():
            q = {}
            for t in i.trades:
                if t.good in TRADED: q[t.good] = q.get(t.good, 0) + t.quantity
            if q: baskets[i.id] = q

    def ratio(me, other):
        """値段の比: 相手の国が前の月に買った運べる財を、自国と相手の値段で測って割る。"""
        v = [(n, me.economy.prices[g], other.economy.prices[g]) for g, n in (baskets.get(other.id) or {}).items() if me.economy.prices.get(g) and other.economy.prices.get(g)]
        return sum(n * x for n, x, _ in v) / sum(n * y for n, _, y in v) if v else None

    note(); new = found(world)

    def initial_rate(me, other):
        wage = first(me, other)
        if (me.id in new) == (other.id in new): return wage
        mine = me.id in new; n, o = (me, other) if mine else (other, me); p = ratio(n, o)
        w = (wage if mine else BASIS * BASIS / max(1, wage)) / BASIS; l = stats.price_level(n.economy, cfg) / stats.price_level(o.economy, cfg)
        e = {"wage": w, "mid": math.sqrt(w * l), "level": l}.get(mode) or l * float(mode.split("*")[1])
        seen.setdefault(f"{me.id if mine else other.id}:{other.id if mine else me.id}", {"turn": world.turn, "w": round(w, 4), "l": round(l, 4), "p": round(p, 4) if p else None, "e": round(e, 4)})
        if mode == "wage": return wage
        return max(1, round((e if mine else 1 / e) * BASIS))

    fx.initial_rate = initial_rate; rows = {n: [] for n in new}; olds = []
    try:
        for _ in range(a.turns):
            measure.queue_scenario_orders(world, scenario, defs, cfg); game.engine.run_turn(world); note()
            settle = {b["currency"] for b in blocs.blocs(world)}  # 決済通貨のレートだけを残す（移民の送金で、ほかの国の通貨のレートも置かれるため）
            for n in new:
                me = world.islands[n]; s = me.stats; d = {k: s[k] for k in KEYS if k in s}; d["wage"] = me.economy.average_wage
                d["fx"] = {k: [round(v / BASIS, 4), round(me.economy.average_wage / max(1, world.islands[int(k)].economy.average_wage), 4), round(ratio(me, world.islands[int(k)]) or 0, 4), round(stats.price_level(me.economy, cfg) / stats.price_level(world.islands[int(k)].economy, cfg), 4)] for k, v in fx.rates(me).items() if int(k) in settle}
                ev = {}
                for x in me.log:
                    if any(w in x.kind for w in EV): ev[x.kind] = ev.get(x.kind, 0) + 1
                d["ev"] = ev
                buy = {}
                for t in me.trades:
                    if t.buyer.startswith("hh:"): buy[t.good] = buy.get(t.good, 0) + t.quantity
                d["hh"] = buy; rows[n].append(d)
            if world.turn % 12 == 0:
                olds.append({i: {k: world.islands[i].stats.get(k) for k in ("gdp", "cpi", "population", "unemployment", "trade.exports", "trade.imports", "fx.swap.borrowed", "fx.swap.lent")} for i in old})
            for i in world.islands.values(): i.scratch.clear(); i.journal.clear(); i.books.clear()
    finally:
        fx.initial_rate = first
    return {"new": {n: {"regime": world.islands[n].regime.get("economy"), "resources": list(world.islands[n].resources)} for n in new}, "first": seen, "rows": rows, "old": olds, "blocs": [{"id": b["id"], "currency": b["currency"], "regime": world.islands[b["currency"]].regime.get("economy"), "members": len(b["members"])} for b in blocs.blocs(world)]}


done = json.load(gzip.open(a.out, "rt")) if os.path.exists(a.out) else {"scene": a.scene, "seed": a.seed, "at": a.at, "turns": a.turns, "modes": {}}
for mode in a.modes.split(","):
    if mode in done["modes"]: continue
    t1 = time.time(); done["modes"][mode] = run(mode); tmp = a.out + ".tmp"
    with gzip.open(tmp, "wt") as f: json.dump(done, f)
    os.replace(tmp, a.out)
    print(mode, f"{time.time() - t1:.0f} 秒", flush=True)
print("全部", f"{time.time() - t0:.0f} 秒")
