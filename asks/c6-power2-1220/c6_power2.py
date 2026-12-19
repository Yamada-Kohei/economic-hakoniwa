"""台帳 C6 の W-254 の残り（倒れた発電所の後に作り直されない島）のわけを見る、記録だけの回し（2 版）。

2 版（c6-power2-1220）で足した物: 燃料の届き方（海外の商人は建国から 120 ターンを過ぎると持ってくる量を
減らし 240 ターンで去る。その後に石炭・燃料が商社の輸入で届くか、届かないなら圏に売りがないのか・引き合わ
ないのか・外貨か）と、民営の参入が火力発電所をどう見ているか（売れる見込みの割合 _fill・島で手に入らない
原料・見込みの利益率と要る利益率）。1 版（c6-power-1220）の記録はそのまま全部ある。

c6-dig-1220 で、電気の能力不足（動いている発電所の全力の合計が使う量に届かない）のほぼ全部が、石炭・原油の
ない市場の島で、民営の火力発電所が倒れた後に次の発電所が建たない形だった（要った 36 件のうち 16 件が終わり
まで着工なし）。そのわけを分ける。動きは変えない（simulate の後で数えるだけ）。

1. 島ごと（初めと 100 ターンごと）: 鉱業資源、島で燃料が採れるか（石炭・原油）、水力発電所を置ける場所の
   一番多い水（標準の計画は水 0.6 未満の場所に建てない。W-148）と 0.6 以上の場所の数
2. 倒れた発電所ごと（撤退の決まりに当たったとき・消えたとき）: 撤退のわけ（idle 動かない・loss 赤字・
   worn 設備が傷みきった）、倒産か、設備の割合、動かないターン・赤字のターン、直近 24 ターンの状態の数
   （input: 燃料待ち、input_price: 燃料が割高、"" 全力…）と稼働率の平均、作り方（石炭・燃料）、電気と燃料の
   値段（初めの値段との比）、燃料の市場（約定・買い・売り）
3. 見る時（倒れた後は次の発電所の工事が始まるまで 6 ターンごとに最大 150 ターン。工事がなく全力の合計が
   使う量に届かない島は 24 ターンごとに 1 島 40 回まで）: 標準の計画の見方（_flows の電気の作る量 ÷
   使う量、建てられる発電所 _producers と、その場所 _site_for・資材 _materials_ok、公共事業費待ち
   _starved、国の工事の数と上限）、貿易で手に入る燃料（_traded）、民営の参入（そのターンの工場の回の
   候補に発電所があったか、あればその建たないわけ、なければ一番見込みのあった候補のわけ）、
   電気の足りなさの記録（finance の shortages）、電気・燃料の値段と市場
4. 島ごとの、電気が 5% 超足りず全力の合計も届かない（能力不足）島×ターンの数
5. 見る時ごとの燃料の届き方 fuel（石炭・燃料・原油ごと: 島の市場、島の値段、海外の商人の売り（量と値段）と
   減らす割合、商社の輸入の見込み（輸入する圏・圏の値段・払える値段・島の値段の下限・払える通貨か・
   引き合うか）、入っている圏・入っていない圏で前のターンに売りのあった圏の数と一番安い値段、商社ごとの
   向き・狙う量・持つ荷・運ぶ途中・最後に注文できた量、前のターンに輸入しようとして注文できなかったか）と、
   発電所ごとの状態（全文）・稼働率・燃料の在庫・燃料を買えなかったわけ
6. 新しい見る時「燃料待ち」: 電気が 5% 超足りず、燃料待ちで止まった発電所のある島を 12 ターンごとに
   1 島 30 回まで
7. 民営の参入の火力発電所の見方 thermal（電気が 5% 超足りないか倒れた後を見ている島の、工場の回の初め）:
   作り方ごとの売れる見込みの割合、品切れの合図の回数と要る量、値段の合図、島で手に入らない原料、
   見込みの利益率と要る利益率
8. 25 ターンごとの世界の燃料: 石炭・燃料・原油を作っている島の数と量、商社が輸出している島の数

    python c6_power2.py --scenario plan --seed 4 --turns 400 --name c6p2-plan-s4

simulate を --gate --out つきで回し、{name}.c6p.json に書く（形は 1 版に足しただけ）。終了コードはいつも 0。
"""

from __future__ import annotations

import json
import sys
from collections import Counter, deque

import hakoniwa_core.modules.failures as failures_mod
import hakoniwa_core.modules.firms as firms_mod
from hakoniwa_core import autoplan as ap
from hakoniwa_core import facilities as fac
from hakoniwa_core import nature, simulate, stock
from hakoniwa_core import trade as trade_mod
from hakoniwa_core.defs.kinds import is_variant
from hakoniwa_core.economy import equipment, is_stopped
from hakoniwa_core.economy.plan import is_planned
from hakoniwa_core.economy.prices import construction_cost, initial_prices, unit_cost
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.trade import merchant
from hakoniwa_core.trade import traders as trade_traders
from hakoniwa_core.units import round_money

AFTER = 150  # 倒れた後に見る最大のターン数
EVERY_AFTER = 6
EVERY_SHORT = 24
SHORT_SNAPS = 40  # 能力の足りない島の見る時の上限（1 島あたり）
FUELS = ("coal", "fuel", "crude_oil")
HYDRO = ("hydro_power_plant", "default")
EVERY_FUEL = 12
FUEL_SNAPS = 30  # 燃料待ちの見る時の上限（1 島あたり）
EVERY_WORLD = 25


def _r(x: float | None, n: int = 3) -> float | None:
    return None if x is None else round(float(x), n)


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a == "--name":
            skip = True
            continue
        rest.append(a)

    exits: dict[
        tuple[int, int], dict
    ] = {}  # (島, 発電所) → 撤退の決まりに当たったときの様子
    bankrupt_at: dict[tuple[int, int], int] = {}
    entry_seen: dict[int, dict] = {}  # 島 → そのターンの工場の回の参入の様子
    plant_ids: dict[
        int, dict[int, tuple[str, str, str]]
    ] = {}  # 島 → 発電所 → (種類, 作り方, 持ち主)
    history: dict[
        tuple[int, int], deque
    ] = {}  # (島, 発電所) → 直近 24 ターンの (状態, 稼働率)
    out: dict = {
        "args": rest,
        "turns": 0,
        "islands": {},
        "falls": [],
        "snaps": [],
        "lacking_short5": Counter(),
        "short5": Counter(),
        "world": [],
        "version": 2,
    }
    watch: dict[int, dict] = {}  # 島 → 倒れた後に見ている物（次の発電所の工事まで）
    short_snaps: Counter = Counter()
    fuel_snaps: Counter = Counter()
    initial: dict[int, dict] = {}

    orig_exit = firms_mod.EntryExit._exit_signal

    def _exit_signal(island, ctx, f, rate, waiting=False, *, actual_books=None):
        r = orig_exit(island, ctx, f, rate, waiting, actual_books=actual_books)
        if r and ctx.config.get("power.good") in fac.outputs_of(ctx.defs, f):
            scrap = round(ctx.config.get("equipment.scrap") * fac.FULL)
            idle_turns = ctx.config.get("firms.exit_idle_turns")
            why = (
                "worn"
                if equipment.condition(f) < scrap
                else (
                    "idle" if f.economy.get("idle_turns", 0) >= idle_turns else "loss"
                )
            )
            exits.setdefault(
                (island.id, f.id),
                {
                    "turn": ctx.turn,
                    "why": why,
                    "cond": equipment.condition(f),
                    "idle": f.economy.get("idle_turns", 0),
                    "loss": f.economy.get("loss_streak", 0),
                    "rate": f.operating_rate,
                    "status": f.status,
                },
            )
        return r

    firms_mod.EntryExit._exit_signal = staticmethod(_exit_signal)

    orig_bk = failures_mod.bankrupt

    def bankrupt(island, ctx, f, run=None):
        bankrupt_at[(island.id, f.id)] = ctx.turn
        return orig_bk(island, ctx, f, run)

    failures_mod.bankrupt = bankrupt
    firms_mod.bankrupt = bankrupt

    orig_try = firms_mod.EntryExit._try_enter
    thermal_seen: dict[
        int, dict
    ] = {}  # 島 → そのターンの工場の回の初めの火力発電所の見方

    def thermal_view(island, ctx) -> list[dict]:
        """民営の参入が火力発電所（燃料を使う発電所）を見る見方（_try_enter と同じ式。記録だけ）。"""
        E = firms_mod.EntryExit
        defs, config = ctx.defs, ctx.config
        settings = config.get("firms")
        power = config.get("power.good")
        prices = firms_mod.average_prices(island, settings["price_turns"])
        wage = island.economy.average_wage
        rates = firms_mod.freight_rates.facility_rates(island, defs, config)
        typical = sum(rates.values()) // len(rates) if rates else 0
        fin = island.economy.finance
        shortages, demand = fin.get("shortages", {}), fin.get("demand", {})
        capacity = E._capacity(island, ctx)
        busy = E._pipeline(island, ctx)
        supplied = E._supplied(island, ctx)
        coming = E._coming(island, ctx)
        threshold = E._threshold(island, ctx)
        hist = list(shortages.get(power, []))
        want = list(demand.get(power, []))
        rows = []
        for kind, fdef in sorted(defs.facilities.items()):
            recipes = fdef["recipes"]
            if not any(
                power in r_["outputs"] and r_.get("inputs") for r_ in recipes.values()
            ):
                continue  # 燃料を使う発電所だけ
            if not firms_mod.private_allowed(defs, island, kind):
                rows.append({"kind": kind, "private": False})
                continue
            capital = round_money(construction_cost(defs, kind, prices, wage))
            for rname, recipe in sorted(recipes.items()):
                if is_variant(rname, recipe) or power not in recipe["outputs"]:
                    continue
                qty = recipe["outputs"][power]
                cost = unit_cost(defs, config, kind, recipe, prices, wage)
                fill = E._fill(
                    recipe, shortages, demand, capacity, prices, cost, settings
                )
                gap = settings["entry_gap"] * qty
                missing = sorted(
                    set(recipe.get("inputs", {}))
                    - set(recipe.get("optional_inputs", ()))
                    - supplied
                    - coming
                )
                est = ctx.formula("entry_return")(
                    island, ctx, kind, rname, prices, typical, capital
                )
                rows.append(
                    {
                        "kind": kind,
                        "recipe": rname,
                        "problem": fac.recipe_problem(defs, island, kind, rname),
                        "busy": bool(busy & set(recipe["outputs"])),
                        "fill": _r(fill, 3),
                        "qty": qty,
                        "gap": _r(gap, 0),
                        "short_hits": sum(1 for x in hist if x >= gap),
                        "short_avg": _r(sum(hist) / len(hist), 0) if hist else None,
                        "demand_avg": _r(sum(want) / len(want), 0) if want else None,
                        "capacity": capacity.get(power, 0),
                        "price": prices.get(power),
                        "cost": cost,
                        "price_signal": prices.get(power, 0)
                        > settings["cost_ratio"] * cost,
                        "missing": missing,
                        "fuel_prices": {
                            g: prices.get(g) for g in recipe.get("inputs", {})
                        },
                        "est": _r(est, 4),
                        "need": _r(threshold, 4),
                    }
                )
        return rows

    def _try_enter(self, island, ctx, blocks, shops=None):
        if shops is not True:
            seen = thermal_seen.get(island.id)
            short = (island.stats.get("power.shortage", 0.0) or 0.0) > 0.05
            if (seen is None or seen["turn"] != ctx.turn) and (
                short or island.id in watch
            ):
                thermal_seen[island.id] = {
                    "turn": ctx.turn,
                    "rows": thermal_view(island, ctx),
                }
        before = len(blocks)
        r = orig_try(self, island, ctx, blocks, shops)
        if shops is not True:
            power = ctx.config.get("power.good")
            mine = blocks[before:]
            pb = [
                (
                    round(float(v), 4),
                    k,
                    reason,
                    {a: str(b)[:40] for a, b in dict(args).items()},
                )
                for v, k, reason, args in mine
                if power
                in {
                    g
                    for r_ in ctx.defs.facilities[k]["recipes"].values()
                    for g in r_["outputs"]
                }
            ]
            top = None
            if mine:
                v, k, reason, args = max(mine, key=lambda b: b[0])
                top = (round(float(v), 4), k, reason)
            entry_seen[island.id] = {
                "turn": ctx.turn,
                "entered": bool(r),
                "power": pb[:4],
                "n": len(mine),
                "top": top,
            }
        return r

    firms_mod.EntryExit._try_enter = _try_enter

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        defs, config = game.defs, game.config
        power = config.get("power.good")
        run = game.engine.run_turn
        spec = defs.facilities[HYDRO[0]]["recipes"][HYDRO[1]]
        water = nature.water_spec(spec)
        plant_kinds = {
            k
            for k, d in defs.facilities.items()
            for r_ in d["recipes"].values()
            if power in r_["outputs"]
        }

        def island_info(isl) -> dict:
            best, wet = 0.0, 0
            for y in range(isl.size):
                for x in range(isl.size):
                    if (
                        fac.placement_problem(
                            defs, isl, HYDRO[0], x, y, HYDRO[1], expand=True
                        )
                        is not None
                    ):
                        continue
                    lv = nature.water_factor(isl, defs, water, x, y, weather=False)
                    best = max(best, lv)
                    wet += lv >= ap.WATER_MIN
            res = sorted(isl.resources)
            return {
                "resources": res,
                "fuel": bool({"coal", "crude_oil"} & set(res)),
                "best_water": _r(best, 2),
                "wet_sites": wet,
                "planned": is_planned(isl, defs),
            }

        def market(isl, good):
            m = next((m for m in isl.markets if m.good == good), None)
            return None if m is None else [m.price, m.volume, m.demand, m.supply]

        def prices(isl):
            p = isl.economy.prices
            ini = initial[isl.id]
            return {
                g: _r(p.get(g, 0) / ini[g], 3) if ini.get(g) else None
                for g in (power, *FUELS)
            }

        def blocked(isl, good, t) -> bool:
            """前のターン（t）の貿易の段で good を輸入しようとした商社がどれも注文を出せなかったか
            （trade.traders.import_blocked と同じ。商社の状態を書き足さずに読むだけ）。"""
            tried = False
            for f in trade_mod.traders_of(isl, config, t + 1):
                it = f.economy.get("trade", {}).get("goods", {}).get(good)
                if not it or it.get("dir") != trade_traders.IMPORT:
                    continue
                rec = it.get(trade_traders.IMPORT_TRY)
                if not rec or rec[0] != t:
                    continue
                if rec[1] > 0:
                    return False
                tried = True
            return tried

        def fuel_chain(isl, t) -> dict | None:
            """燃料（石炭・燃料・原油）の届き方。貿易を始めていない島は None。"""
            st = isl.ext.get(trade_mod.KEY)
            if not st or "since" not in st:
                return None
            found = trade_traders.prospects(isl, defs, config)
            offers = {g: [q, pr] for g, q, pr in merchant.offers(isl, defs, config, t)}
            vw = trade_traders.views(isl)
            far = trade_traders.far_views(isl)
            traders = trade_mod.traders_of(isl, config)
            res: dict = {
                "taper": _r(merchant.taper(isl, config, t), 3),
                "traders": len(traders),
            }
            for g in FUELS:
                p = found.get(g)
                on = [v for v in vw.values() if g in v.get("supply", ())]
                items = [
                    it
                    for f in traders
                    if (it := f.economy.get("trade", {}).get("goods", {}).get(g))
                ]
                res[g] = {
                    "mkt": market(isl, g),
                    "home": isl.economy.prices.get(g),
                    "merchant": offers.get(g),
                    "imp": None
                    if p is None
                    else {
                        "bloc": p.import_bloc,
                        "price": p.import_price,
                        "limit": p.import_limit,
                        "floor": p.import_floor,
                        "payable": p.import_payable,
                        "ok": trade_traders.importable(p),
                    },
                    "blocs": len(vw),
                    "on_sale": len(on),
                    "low": min(
                        (v.get("prices", {}).get(g) or 0 for v in on), default=None
                    ),
                    "far_on_sale": sum(
                        1 for v in far.values() if g in v.get("supply", ())
                    ),
                    "traders": [
                        [
                            it.get("dir"),
                            it.get("m", 0),
                            (it.get("held") or [0])[0],
                            it.get("transit", 0),
                            it.get(trade_traders.IMPORT_TRY),
                            it.get("why"),
                        ]
                        for it in items[:4]
                    ],
                    "blocked": blocked(isl, g, t),
                }
            return res

        def plants_of(isl) -> list:
            """発電所ごとの [番号, 種類, 作り方, 持ち主, 状態（全文）, 稼働率, 石炭・燃料の在庫,
            燃料を買えなかったわけ]。"""
            rows = []
            for f in isl.facilities:
                if f.kind not in plant_kinds or not f.built:
                    continue
                short = f.economy.get("short", {})
                rows.append(
                    [
                        f.id,
                        f.kind,
                        f.recipe,
                        "p" if f.owner == OWNER_PRIVATE else "s",
                        f.status or "",
                        f.operating_rate,
                        {g: stock.total(f.stock, g) for g in ("coal", "fuel")},
                        {g: short[g] for g in FUELS if g in short},
                    ]
                )
            return rows

        def snap(isl, t, why) -> dict:
            sup, dem = ap._flows(isl, defs, config)
            prods = list(ap._producers(defs, config, isl, power))
            sites = [
                f
                for f in isl.facilities
                if not f.built
                and (f.owner == ap.OWNER_STATE or not f.ext.get("waiting"))
            ]
            limit = ap.MAX_SITES + (
                1 if ap._hireable(isl, config) > ap.BUSY_UNEMPLOYMENT else 0
            )
            traded = ap._traded(isl, config)
            e = entry_seen.get(isl.id)
            return {
                "island": isl.id,
                "turn": t,
                "why": why,
                "flows": _r(sup.get(power, 0) / dem[power], 3)
                if dem.get(power)
                else None,
                "margin": ap.POWER_MARGIN,
                "producers": [
                    {
                        "kind": k,
                        "recipe": r_,
                        "site": ap._site_for(isl, defs, config, k, r_) is not None,
                        "materials": ap._materials_ok(isl, defs, config, k),
                    }
                    for k, r_ in prods
                ],
                "traded_fuel": sorted(set(FUELS) & traded),
                "starved": ap._starved(isl),
                "sites": len(sites),
                "limit": limit,
                "entry": e if e is not None and e["turn"] == t else None,
                "short_hist": list(
                    isl.economy.finance.get("shortages", {}).get(power, [])
                )[-6:],
                "prices": prices(isl),
                "markets": {g: market(isl, g) for g in (power, *FUELS)},
                "shortage": _r(isl.stats.get("power.shortage", 0.0), 3),
                "plants": plants_of(isl),
                "fuel": fuel_chain(isl, t),
                "thermal": (
                    thermal_seen[isl.id]["rows"]
                    if isl.id in thermal_seen and thermal_seen[isl.id]["turn"] == t
                    else None
                ),
            }

        def world_fuel(world, t) -> dict:
            """世界の燃料: 作っている島の数と量（統計 production.*）、商社が輸出している島の数。"""
            row: dict = {"turn": t}
            for g in FUELS:
                made = [
                    isl.stats.get(f"production.{g}", 0.0) or 0.0
                    for isl in world.islands.values()
                    if isl.has_economy
                ]
                exporters = 0
                for isl in world.islands.values():
                    if not isl.has_economy or not isl.ext.get(trade_mod.KEY):
                        continue
                    if any(
                        (it := f.economy.get("trade", {}).get("goods", {}).get(g))
                        and it.get("dir") == trade_traders.EXPORT
                        and it.get("x", 0) > 0
                        for f in trade_mod.traders_of(isl, config)
                    ):
                        exporters += 1
                row[g] = {
                    "islands": sum(1 for x in made if x > 0),
                    "amount": _r(sum(made), 1),
                    "exporters": exporters,
                }
            return row

        def run_turn(world):
            rep = run(world)
            t = world.turn
            out["turns"] += 1
            for isl in world.islands.values():
                if not isl.has_economy:
                    continue
                i = isl.id
                if i not in initial:
                    initial[i] = dict(initial_prices(defs, config, base_resources(isl)))
                if t == 1 or t % 100 == 0:
                    out["islands"].setdefault(str(i), {})[str(t)] = island_info(isl)
                now: dict[int, tuple[str, str, str]] = {}
                active, new_sites = [], 0
                for f in isl.facilities:
                    if f.kind not in plant_kinds:
                        continue
                    if not f.built:
                        if f.id not in plant_ids.get(i, {}):
                            new_sites += 1
                        now[f.id] = (f.kind, f.recipe, "site")
                        continue
                    own = "p" if f.owner == OWNER_PRIVATE else "s"
                    now[f.id] = (f.kind, f.recipe, own)
                    h = history.setdefault((i, f.id), deque(maxlen=24))
                    h.append((f.status or "", f.operating_rate))
                    if not is_stopped(f):
                        active.append(f)
                before = plant_ids.get(i, {})
                gone = [
                    fid
                    for fid, v in before.items()
                    if fid not in now and v[2] != "site"
                ]
                # 前のターンに工事だった物が今もない（やめた工事）は数えない
                plant_ids[i] = now
                st = isl.stats
                shortage = st.get("power.shortage", 0.0) or 0.0
                demand = st.get("power.demand", 0.0) or 0.0
                nominal = (
                    sum(
                        fac.scale(
                            fac.outputs_of(defs, f).get(power, 0), fac.equipment_cap(f)
                        )
                        for f in active
                    )
                    / 1000
                )
                lacking = demand > 0 and nominal < demand * 0.95
                if shortage > 0.05:
                    out["short5"][str(i)] += 1
                    if lacking:
                        out["lacking_short5"][str(i)] += 1
                for fid in gone:
                    kind, recipe, own = before[fid]
                    k = (i, fid)
                    h = history.pop(k, deque())
                    rec = {
                        "island": i,
                        "turn": t,
                        "id": fid,
                        "kind": kind,
                        "recipe": recipe,
                        "owner": own,
                        "exit": exits.pop(k, None),
                        "bankrupt": bankrupt_at.get(k),
                        "statuses": dict(Counter(s for s, _ in h)),
                        "rate24": _r(sum(r_ for _, r_ in h) / len(h), 1) if h else None,
                        "prices": prices(isl),
                        "markets": {g: market(isl, g) for g in (power, *FUELS)},
                        "lacking": lacking,
                        "shortage": _r(shortage, 3),
                        "next_site": None,
                    }
                    out["falls"].append(rec)
                    watch[i] = {"rec": rec, "from": t}
                    out["snaps"].append(snap(isl, t, "倒れた"))
                w = watch.get(i)
                if w is not None and w["from"] != t:
                    if new_sites:
                        w["rec"]["next_site"] = t
                        del watch[i]
                    elif t - w["from"] > AFTER:
                        del watch[i]
                    elif (t - w["from"]) % EVERY_AFTER == 0:
                        out["snaps"].append(snap(isl, t, "倒れた後"))
                elif (
                    w is None
                    and lacking
                    and not any(v[2] == "site" for v in now.values())
                    and t % EVERY_SHORT == 0
                    and short_snaps[i] < SHORT_SNAPS
                ):
                    short_snaps[i] += 1
                    out["snaps"].append(snap(isl, t, "能力不足"))
                if (
                    shortage > 0.05
                    and t % EVERY_FUEL == 0
                    and fuel_snaps[i] < FUEL_SNAPS
                    and any((f.status or "").startswith("input") for f in active)
                ):
                    fuel_snaps[i] += 1
                    out["snaps"].append(snap(isl, t, "燃料待ち"))
            if t % EVERY_WORLD == 0:
                out["world"].append(world_fuel(world, t))
            return rep

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["lacking_short5"] = dict(out["lacking_short5"])
    out["short5"] = dict(out["short5"])
    with open(f"{name}.c6p.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, default=str)
    print(
        "simulate の戻り値",
        code,
        "倒れた発電所",
        len(out["falls"]),
        "見る時",
        len(out["snaps"]),
    )
    return 0  # 記録だけ。受付が出力を取るよう必ず 0 で終わる


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
