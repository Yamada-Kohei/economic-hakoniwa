"""台帳 C6（W-200 の残り。根の地図の 2-b・2-c）の調べの、記録だけの回し（動きは変えない）。

c6-dig-1220 の「作り手が消えた後の長い品切れ」で、衣料の次に多かったのが自動車部品（110 件。どれも市場経済の
島の民営の部品工場の後で、91 件は「動かない」で撤退した後、うち 21 件は終わりまで建ち直らない。T149 以降に
始まり、島に買いたい量のあった 81 件で買えたのは合わせて 28%）。なぜ部品工場が動かなくなるのか（自動車工場が買わない
のか・原料が無いのか・原料が高いのか）と、なぜ次の部品工場が建たないのかを見る。

simulate を --gate --out つきで回し、毎ターン数えて {name}.parts.json に書く。終了コードはいつも 0（両方の
出力ができていれば）。見る施設は既定で自動車部品工場（作る物 auto_parts、使う施設 automobile_plant）。
環境変数 C6P_KIND・C6P_GOOD・C6P_USER で替えられる（試しのときだけ）。

1. status: 25 ターンごとの区切りで、部品工場と自動車工場の状態（全力・売れ行き target・原料の品切れ
   input:財・原料が高い input_price:財 など）の施設×ターンの数（持ち主 p 民営・s 国営、島の体制ごと）
2. exits: 部品工場と自動車工場が撤退の決まりに当たったとき: ターン・島・番号・わけ（worn・idle・loss）・
   動かないターン・赤字のターン・稼働率・状態、部品工場は直前 14 ターンの [ターン, 稼働率, 操業目標, 状態,
   全力の変動費の利益, 部品の在庫, 島の部品の値段]、島の自動車工場の [持ち主, 稼働率, 状態, 部品の在庫]、
   部品の市場（約定・買いたい量・売りの量・値段）、部品の品切れと買いたい量の直近 12 ターン。
   bankrupt: 倒産したターン
3. episodes: 島の部品工場（建った物で閉鎖・差し押さえの途中でない物）が 0 になった続き（T60 以降）ごとに、
   始まり・終わりと、見る時（初めの 12 ターンは毎ターン、その後は 3 ターンごと、1 続きで 60 回まで、最長
   150 ターン）: 部品の市場、自動車工場、部品の輸入（c6-wear と同じ形）、民営の参入が部品工場を見る見方
   （作り方ごと: _fill・品切れの合図の回数・値段の合図・島で手に入らない原料・品切れの原料・見込みの利益率と
   要る利益率・元手と補助・資本家の出せるお金）、そのターンの参入（建てた施設、部品工場の止まったわけ、
   一番見込みのあった候補のわけ）、部品工場の工事（国営・民営）、鋼鉄・化学品・衣料・機械の市場
4. world: 25 ターンごとに、体制ごとの部品工場と自動車工場（建った物・動く物）、その 25 ターンの世界の部品と
   自動車の産出、部品の品切れのあった島×ターン

    python c6_parts.py --scenario plan --seed 1 --turns 500 --name c6pa-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter, deque

import hakoniwa_core.modules.failures as failures_mod
import hakoniwa_core.modules.firms as firms_mod
from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stock
from hakoniwa_core import trade as trade_mod
from hakoniwa_core.defs.kinds import is_variant
from hakoniwa_core.economy import equipment, is_stopped
from hakoniwa_core.economy.plan import is_planned
from hakoniwa_core.economy.prices import construction_cost, unit_cost, variable_profit
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.trade import traders as trade_traders
from hakoniwa_core.units import round_money

KIND = os.environ.get("C6P_KIND", "auto_parts_plant")
GOOD = os.environ.get("C6P_GOOD", "auto_parts")
USER = os.environ.get("C6P_USER", "automobile_plant")
FINAL = "automobile"  # 世界の産出を数える使う側の財
INPUTS = ("steel", "chemicals", "clothing", "machinery")
EPISODE_FROM = int(os.environ.get("C6P_EPISODE_FROM", "60"))  # 試しのときだけ変える
EPISODE_MAX = 150
SNAPS = 60
EVERY_WORLD = 25
HISTORY = 14


def _r(x, n: int = 3):
    return None if x is None else round(float(x), n)


def _owner(f) -> str:
    return "p" if f.owner == OWNER_PRIVATE else "s"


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

    out: dict = {
        "args": rest,
        "kind": KIND,
        "good": GOOD,
        "user": USER,
        "turns": 0,
        "status": {},
        "exits": [],
        "bankrupt": [],
        "episodes": [],
        "world": [],
        "version": 1,
    }
    open_ep: dict[int, dict] = {}  # 島 → 開いている続き
    view_seen: dict[int, dict] = {}  # 島 → そのターンの工場の回の初めの部品工場の見方
    entry_seen: dict[int, dict] = {}  # 島 → そのターンの工場の回の参入の様子
    history: dict[tuple[int, int], deque] = {}  # (島, 工場) → 直前のターンの様子
    world_acc = {"made": 0, "final": 0, "short_turns": 0}

    def market(isl, g):
        for m in isl.markets:
            if m.good == g:
                return [m.volume, m.demand, m.supply, isl.economy.prices.get(g)]
        return None

    def users(isl):
        return [
            [
                _owner(f),
                f.operating_rate,
                (f.status or "")[:30],
                stock.total(f.stock, GOOD),
            ]
            for f in isl.facilities
            if f.kind == USER and f.built and not is_stopped(f)
        ]

    def hists(isl, n: int = 12):
        fin = isl.economy.finance
        return {
            "short": list(fin.get("shortages", {}).get(GOOD, []))[-n:],
            "demand": list(fin.get("demand", {}).get(GOOD, []))[-n:],
        }

    orig_exit = firms_mod.EntryExit._exit_signal

    def _exit_signal(island, ctx, f, rate, waiting=False, *, actual_books=None):
        r = orig_exit(island, ctx, f, rate, waiting, actual_books=actual_books)
        if r and f.kind in (KIND, USER):
            scrap = round(ctx.config.get("equipment.scrap") * fac.FULL)
            idle_turns = ctx.config.get("firms.exit_idle_turns")
            why = (
                "worn"
                if equipment.condition(f) < scrap
                else (
                    "idle" if f.economy.get("idle_turns", 0) >= idle_turns else "loss"
                )
            )
            rec = {
                "turn": ctx.turn,
                "island": island.id,
                "f": f.id,
                "kind": f.kind,
                "owner": _owner(f),
                "recipe": f.recipe,
                "why": why,
                "cond": equipment.condition(f),
                "idle": f.economy.get("idle_turns", 0),
                "loss": f.economy.get("loss_streak", 0),
                "rate": f.operating_rate,
                "status": (f.status or "")[:60],
                "planned": is_planned(island, ctx.defs),
            }
            if f.kind == KIND:
                rec["history"] = list(history.get((island.id, f.id), ()))
                rec["users"] = users(island)
                rec["market"] = market(island, GOOD)
                rec["hists"] = hists(island)
                rec["others"] = sum(
                    1
                    for g in island.facilities
                    if g.kind == KIND and g.built and not is_stopped(g) and g.id != f.id
                )
            out["exits"].append(rec)
        return r

    firms_mod.EntryExit._exit_signal = staticmethod(_exit_signal)

    orig_bk = failures_mod.bankrupt

    def bankrupt(island, ctx, f, run=None):
        if f.kind in (KIND, USER):
            out["bankrupt"].append([ctx.turn, island.id, f.id, f.kind])
        return orig_bk(island, ctx, f, run)

    failures_mod.bankrupt = bankrupt
    firms_mod.bankrupt = bankrupt

    def kind_view(island, ctx) -> dict:
        """民営の参入が部品工場を見る見方（_try_enter と同じ式。記録だけ）。"""
        E = firms_mod.EntryExit
        defs, config = ctx.defs, ctx.config
        settings = config.get("firms")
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
        hist = list(shortages.get(GOOD, []))
        res: dict = {
            "allowed": firms_mod.private_allowed(defs, island, KIND),
            "busy": GOOD in busy,
            "need": _r(threshold, 4),
            "spare": firms_mod.owners_spare(island, defs, config),
            "price": prices.get(GOOD),
            "short_hist": hist[-6:],
            "demand_hist": list(demand.get(GOOD, []))[-6:],
            "capacity": capacity.get(GOOD, 0),
            "recipes": {},
        }
        if not res["allowed"]:
            return res
        fdef = defs.facilities[KIND]
        capital = round_money(construction_cost(defs, KIND, prices, wage))
        res["capital"] = capital
        for rname, recipe in sorted(fdef["recipes"].items()):
            if is_variant(rname, recipe) or GOOD not in recipe["outputs"]:
                continue
            problem = fac.recipe_problem(defs, island, KIND, rname)
            if problem is not None:
                res["recipes"][rname] = {"problem": str(problem)[:40]}
                continue
            cost = unit_cost(defs, config, KIND, recipe, prices, wage)
            fill = E._fill(recipe, shortages, demand, capacity, prices, cost, settings)
            qty = recipe["outputs"][GOOD]
            gap = settings["entry_gap"] * qty
            missing = sorted(
                set(recipe.get("inputs", {}))
                - set(recipe.get("optional_inputs", ()))
                - supplied
                - coming
            )
            short = E._inputs_short(recipe, shortages, settings)
            sub_rate = firms_mod.capital_subsidy(island, KIND, recipe)
            est = ctx.formula("entry_return")(
                island, ctx, KIND, rname, prices, typical, capital
            )
            res["recipes"][rname] = {
                "fill": _r(fill, 3),
                "qty": qty,
                "short_hits": sum(1 for x in hist if x >= gap),
                "cost": cost,
                "price_signal": prices.get(GOOD, 0) > settings["cost_ratio"] * cost,
                "missing": missing,
                "inputs_short": short,
                "input_prices": {g: prices.get(g) for g in recipe.get("inputs", {})},
                "est": _r(est, 4),
                "subsidy_rate": _r(sub_rate, 3),
            }
        return res

    orig_try = firms_mod.EntryExit._try_enter

    def _try_enter(self, island, ctx, blocks, shops=None):
        watched = island.id in open_ep
        if watched and shops is not True:
            seen = view_seen.get(island.id)
            if seen is None or seen["turn"] != ctx.turn:
                view_seen[island.id] = {
                    "turn": ctx.turn,
                    "view": kind_view(island, ctx),
                }
        before = len(blocks)
        ids = {f.id for f in island.facilities} if watched else None
        r = orig_try(self, island, ctx, blocks, shops)
        if watched and shops is not True:
            mine = blocks[before:]
            new = [f.kind for f in island.facilities if f.id not in ids]
            kind_blocks = [
                (
                    round(float(v), 4),
                    reason,
                    {a: str(b)[:40] for a, b in dict(args).items()},
                )
                for v, k, reason, args in mine
                if k == KIND
            ]
            top = None
            if mine:
                v, k, reason, _ = max(mine, key=lambda b: b[0])
                top = (round(float(v), 4), k, reason)
            rec = entry_seen.get(island.id)
            if rec is None or rec["turn"] != ctx.turn:
                rec = entry_seen[island.id] = {"turn": ctx.turn, "rounds": []}
            rec["rounds"].append(
                {
                    "shops": shops,
                    "entered": bool(r),
                    "new": new,
                    "kind": kind_blocks[:3],
                    "n": len(mine),
                    "top": top,
                }
            )
        return r

    firms_mod.EntryExit._try_enter = _try_enter

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        defs, config = game.defs, game.config
        run = game.engine.run_turn

        def imports(isl):
            st = isl.ext.get(trade_mod.KEY)
            if not st or "since" not in st:
                return None
            p = trade_traders.prospects(isl, defs, config).get(GOOD)
            items = [
                it
                for f in trade_mod.traders_of(isl, config)
                if (it := f.economy.get("trade", {}).get("goods", {}).get(GOOD))
            ]
            vw = trade_traders.views(isl)
            on = [v for v in vw.values() if GOOD in v.get("supply", ())]
            return {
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
                "on_sale": len(on),
                "low": min(
                    (v.get("prices", {}).get(GOOD) or 0 for v in on), default=None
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
            }

        def run_turn(world):
            rep = run(world)
            t = world.turn
            out["turns"] += 1
            bucket = str((t // EVERY_WORLD) * EVERY_WORLD)
            st_bucket = out["status"].setdefault(bucket, {})
            regime_cells: dict = {}
            rates_cache: dict = {}
            for isl in world.islands.values():
                if not isl.has_economy:
                    continue
                i = isl.id
                reg = isl.regime.get("economy")
                prices = isl.economy.prices
                world_acc["made"] += isl.stats.get(f"production.{GOOD}", 0)
                world_acc["final"] += isl.stats.get(f"production.{FINAL}", 0)
                short = list(isl.economy.finance.get("shortages", {}).get(GOOD, []))
                if short and short[-1] > 0:
                    world_acc["short_turns"] += 1
                active = []
                cell = regime_cells.setdefault(reg, [0, 0, 0, 0, 0])
                cell[0] += 1
                for f in isl.facilities:
                    if f.kind not in (KIND, USER) or not f.built:
                        continue
                    stopped = is_stopped(f)
                    k = "k" if f.kind == KIND else "u"
                    if f.kind == KIND:
                        cell[1] += 1
                        cell[2] += 0 if stopped else 1
                    else:
                        cell[3] += 1
                        cell[4] += 0 if stopped else 1
                    if stopped:
                        continue
                    status = f.status or "full"
                    key = f"{k}.{_owner(f)}.{reg}"
                    st_bucket.setdefault(key, Counter())[status[:40]] += 1
                    if f.kind == KIND:
                        active.append(f)
                        if f.owner == OWNER_PRIVATE:
                            rates = rates_cache.get(i)
                            if rates is None:
                                rates = rates_cache[i] = (
                                    firms_mod.freight_rates.facility_rates(
                                        isl, defs, config
                                    )
                                )
                            profit = variable_profit(
                                defs,
                                config,
                                f,
                                prices,
                                f.economy.get("wage", 0),
                                rates.get(f.id, 0),
                            )
                            history.setdefault(
                                (i, f.id), deque(maxlen=HISTORY)
                            ).append(
                                [
                                    t,
                                    f.operating_rate,
                                    f.economy.get("target"),
                                    status[:30],
                                    profit,
                                    stock.total(f.stock, GOOD),
                                    prices.get(GOOD),
                                ]
                            )
                ep = open_ep.get(i)
                if ep is not None:
                    if active:
                        ep["end"] = t
                        ep["back_owner"] = sorted({_owner(f) for f in active})
                        out["episodes"].append(ep)
                        del open_ep[i]
                    else:
                        age = t - ep["start"]
                        if age > EPISODE_MAX:
                            ep["end"] = None
                            ep["cut"] = t
                            out["episodes"].append(ep)
                            del open_ep[i]
                        elif (age <= 12 or age % 3 == 0) and len(ep["snaps"]) < SNAPS:
                            sites = [
                                _owner(f)
                                for f in isl.facilities
                                if f.kind == KIND and not f.built
                            ]
                            vs = view_seen.get(i)
                            es = entry_seen.get(i)
                            ep["snaps"].append(
                                {
                                    "t": t,
                                    "market": market(isl, GOOD),
                                    "inputs": {g: market(isl, g) for g in INPUTS},
                                    "users": users(isl),
                                    "hists": hists(isl, 6),
                                    "imports": imports(isl),
                                    "sites": sites,
                                    "view": vs["view"]
                                    if vs and vs["turn"] == t
                                    else None,
                                    "entry": es["rounds"]
                                    if es and es["turn"] == t
                                    else None,
                                    "entry_block": isl.economy.finance.get(
                                        "entry_block"
                                    ),
                                }
                            )
                elif not active and t >= EPISODE_FROM and active_before.get(i, 0):
                    open_ep[i] = {
                        "island": i,
                        "start": t,
                        "planned": is_planned(isl, defs),
                        "regime": reg,
                        "users_at_start": len(users(isl)),
                        "last_exit": next(
                            (
                                {k: v for k, v in e.items() if k != "history"}
                                for e in reversed(out["exits"])
                                if e["island"] == i and e["kind"] == KIND
                            ),
                            None,
                        ),
                        "snaps": [],
                    }
                active_before[i] = len(active)
            if t % EVERY_WORLD == 0:
                out["world"].append(
                    {
                        "t": t,
                        "cells": regime_cells,
                        "made": world_acc["made"],
                        "final": world_acc["final"],
                        "short_turns": world_acc["short_turns"],
                    }
                )
                world_acc.update(made=0, final=0, short_turns=0)
            return rep

        game.engine.run_turn = run_turn
        return game

    active_before: dict[int, int] = {}
    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    for ep in open_ep.values():
        ep["end"] = None
        out["episodes"].append(ep)
    out["status"] = {
        b: {k: dict(c) for k, c in cells.items()} for b, cells in out["status"].items()
    }
    with open(f"{name}.parts.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps(
            {
                "exits": len(out["exits"]),
                "episodes": len(out["episodes"]),
                "world": out["world"][-1:] if out["world"] else None,
            },
            ensure_ascii=False,
        ),
    )
    return (
        0
        if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.parts.json")
        else 1
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
