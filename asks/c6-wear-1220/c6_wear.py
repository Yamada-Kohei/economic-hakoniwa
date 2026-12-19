"""台帳 C6（建て替えを前もって。根の地図の 2-c）の調べの、記録だけの回し（動きは変えない）。

建国の初めの施設の繊維工場（PO-72、建国のターンに新品）は、市場経済の島では民営で、直す採算が合わないまま
傷み、同じころ（T180 ごろ）に「設備が傷みきった」で閉じる（c6-dig-1220 の長い衣料の品切れのうち、傷みで
閉じた繊維工場の後の 97 件の 56 件が T180〜T209 に始まる）。12-06 の PO-72 の測り（w269-po72-1206、300
ターン）では、none の場面で T180 から世界の衣料の充足率の中央値が 0.92 → 0.12（T240）に落ち、市場経済・
混合経済の島の繊維工場がほとんど建ち直らなかった。今の main で同じことが起きるか、起きるならなぜ建ち直らない
かを見る。

simulate を --gate --out つきで回し、毎ターン数えて {name}.wear.json に書く。終了コードはいつも 0（両方の
出力ができていれば）。

1. mills: 民営の繊維工場（建った物）ごとに、6 ターンごと（T150〜T240 は毎ターン）: [ターン, 島, 番号,
   作り方, 建った物として初めて見たターン（1 なら建国の工場）, 設備の割合, 操業目標, 稼働率, 状態,
   直したいか, 全力の変動費の利益（直近の値段の平均で。市場の段の直すかの比べと同じ式）,
   直して持ち続ける年の費用, 直す採算が合うか]
2. exits: 民営の繊維工場の撤退の決まりに当たったとき: ターン・島・番号・わけ（worn・idle・loss）・設備の割合・
   動かないターン・赤字のターン・稼働率・状態。bankrupt: 倒産したターン
3. episodes: 島の動く繊維工場が 0 になった続き（T60 以降）ごとに、始まり・終わり（建ち直ったターン）と、
   見る時（初めの 12 ターンは毎ターン、その後は 3 ターンごと、1 続きで 60 回まで、最長 150 ターン）:
   衣料の市場（約定・買いたい量・売りの量・値段）、衣料の輸入（輸入する圏・圏の値段・払える値段・島の値段の
   下限・払える通貨か・引き合うか、商社ごとの向き・狙う量・持つ荷・運ぶ途中・最後に注文できた量）、
   民営の参入が繊維工場を見る見方（作り方ごと: 売れる見込みの割合 _fill・品切れの合図の回数・値段の合図・
   島で手に入らない原料・品切れの原料・見込みの利益率と要る利益率・建てる元手と補助・資本家の出せるお金）、
   そのターンの参入（建てた施設の種類、繊維工場の止まったわけ、一番見込みのあった候補のわけ）、繊維工場の
   工事（国営・民営）、綿と化学品の市場、綿の作り手の数
4. world: 25 ターンごとに、島の衣料の充足率（家計の持つ衣料 ÷ 人数 × 目安）の中央値と 6 割未満の島の数、
   繊維工場（体制ごとの建った物・動く物）

    python c6_wear.py --scenario none --seed 1 --turns 300 --name c6w-none-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys

import hakoniwa_core.modules.failures as failures_mod
import hakoniwa_core.modules.firms as firms_mod
from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core import trade as trade_mod
from hakoniwa_core.defs.kinds import is_variant
from hakoniwa_core.economy import equipment, is_stopped, needs
from hakoniwa_core.economy.plan import is_planned
from hakoniwa_core.economy.prices import construction_cost, unit_cost, variable_profit
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.trade import traders as trade_traders
from hakoniwa_core.units import round_money

GOOD = "clothing"
MILL = "textile_mill"
EVERY = 6
DENSE = (150, 240)  # この間は毎ターン工場を見る
EPISODE_FROM = int(os.environ.get("C6W_EPISODE_FROM", "60"))  # 試しのときだけ変える
EPISODE_MAX = 150
SNAPS = 60
EVERY_WORLD = 25


def _r(x, n: int = 3):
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

    out: dict = {
        "args": rest,
        "turns": 0,
        "mills": [],
        "exits": [],
        "bankrupt": [],
        "episodes": [],
        "world": [],
        "version": 1,
    }
    open_ep: dict[int, dict] = {}  # 島 → 開いている続き
    view_seen: dict[int, dict] = {}  # 島 → そのターンの工場の回の初めの繊維工場の見方
    entry_seen: dict[int, dict] = {}  # 島 → そのターンの工場の回の参入の様子
    first_seen: dict[
        tuple[int, int], int
    ] = {}  # (島, 工場) → 建った物として初めて見たターン

    orig_exit = firms_mod.EntryExit._exit_signal

    def _exit_signal(island, ctx, f, rate, waiting=False, *, actual_books=None):
        r = orig_exit(island, ctx, f, rate, waiting, actual_books=actual_books)
        if r and f.kind == MILL:
            scrap = round(ctx.config.get("equipment.scrap") * fac.FULL)
            idle_turns = ctx.config.get("firms.exit_idle_turns")
            why = (
                "worn"
                if equipment.condition(f) < scrap
                else (
                    "idle" if f.economy.get("idle_turns", 0) >= idle_turns else "loss"
                )
            )
            out["exits"].append(
                {
                    "turn": ctx.turn,
                    "island": island.id,
                    "f": f.id,
                    "owner": "p" if f.owner == OWNER_PRIVATE else "s",
                    "why": why,
                    "cond": equipment.condition(f),
                    "idle": f.economy.get("idle_turns", 0),
                    "loss": f.economy.get("loss_streak", 0),
                    "rate": f.operating_rate,
                    "status": (f.status or "")[:60],
                }
            )
        return r

    firms_mod.EntryExit._exit_signal = staticmethod(_exit_signal)

    orig_bk = failures_mod.bankrupt

    def bankrupt(island, ctx, f, run=None):
        if f.kind == MILL:
            out["bankrupt"].append([ctx.turn, island.id, f.id])
        return orig_bk(island, ctx, f, run)

    failures_mod.bankrupt = bankrupt
    firms_mod.bankrupt = bankrupt

    def mill_view(island, ctx) -> dict:
        """民営の参入が繊維工場を見る見方（_try_enter と同じ式。記録だけ）。"""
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
        want = list(demand.get(GOOD, []))
        res: dict = {
            "allowed": firms_mod.private_allowed(defs, island, MILL),
            "busy": GOOD in busy,
            "need": _r(threshold, 4),
            "spare": firms_mod.owners_spare(island, defs, config),
            "price": prices.get(GOOD),
            "short_hist": hist[-6:],
            "demand_hist": want[-6:],
            "capacity": capacity.get(GOOD, 0),
            "recipes": {},
        }
        if not res["allowed"]:
            return res
        fdef = defs.facilities[MILL]
        capital = round_money(construction_cost(defs, MILL, prices, wage))
        res["capital"] = capital
        for rname, recipe in sorted(fdef["recipes"].items()):
            if is_variant(rname, recipe) or GOOD not in recipe["outputs"]:
                continue
            problem = fac.recipe_problem(defs, island, MILL, rname)
            if problem is not None:
                res["recipes"][rname] = {"problem": str(problem)[:40]}
                continue
            cost = unit_cost(defs, config, MILL, recipe, prices, wage)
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
            sub_rate = firms_mod.capital_subsidy(island, MILL, recipe)
            est = ctx.formula("entry_return")(
                island, ctx, MILL, rname, prices, typical, capital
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
                    "view": mill_view(island, ctx),
                }
        before = len(blocks)
        ids = {f.id for f in island.facilities} if watched else None
        r = orig_try(self, island, ctx, blocks, shops)
        if watched and shops is not True:
            mine = blocks[before:]
            new = [f.kind for f in island.facilities if f.id not in ids]
            mill_blocks = [
                (
                    round(float(v), 4),
                    reason,
                    {a: str(b)[:40] for a, b in dict(args).items()},
                )
                for v, k, reason, args in mine
                if k == MILL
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
                    "mill": mill_blocks[:3],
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
        target = needs.target_of(config, GOOD)

        def market(isl, g):
            for m in isl.markets:
                if m.good == g:
                    return [m.volume, m.demand, m.supply, isl.economy.prices.get(g)]
            return None

        def imports(isl, t):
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

        def mill_rows(isl, t, prices_cache):
            rows = []
            rates = None
            for f in isl.facilities:
                if f.kind != MILL or not f.built or f.owner != OWNER_PRIVATE:
                    continue
                if rates is None:
                    rates = firms_mod.freight_rates.facility_rates(isl, defs, config)
                prices = prices_cache.get(isl.id)
                if prices is None:
                    prices = prices_cache[isl.id] = firms_mod.average_prices(
                        isl, config.get("firms.price_turns")
                    )
                wage = f.economy.get("wage", 0)
                profit = variable_profit(
                    defs, config, f, prices, wage, rates.get(f.id, 0)
                )
                yearly = equipment.yearly_cost(defs, config, f, prices)
                rows.append(
                    [
                        t,
                        isl.id,
                        f.id,
                        f.recipe,
                        first_seen.setdefault((isl.id, f.id), t),
                        equipment.condition(f),
                        f.economy.get("target"),
                        f.operating_rate,
                        (f.status or "")[:40],
                        equipment.needs_repair(defs, config, f),
                        profit,
                        _r(yearly, 0),
                        equipment.worthwhile(defs, config, f, profit, prices),
                    ]
                )
            return rows

        def run_turn(world):
            rep = run(world)
            t = world.turn
            out["turns"] += 1
            dense = DENSE[0] <= t <= DENSE[1]
            prices_cache: dict = {}
            fills, under = [], 0
            regime_mills: dict = {}
            for isl in world.islands.values():
                if not isl.has_economy:
                    continue
                i = isl.id
                active = [
                    f
                    for f in isl.facilities
                    if f.kind == MILL and f.built and not is_stopped(f)
                ]
                ids = {f.id for f in isl.facilities if f.kind == MILL}
                for f in isl.facilities:
                    if f.kind == MILL and f.built:
                        first_seen.setdefault((i, f.id), t)
                if t % EVERY == 0 or dense:
                    out["mills"].extend(mill_rows(isl, t, prices_cache))
                if t % EVERY_WORLD == 0:
                    held = full = 0
                    for h in isl.economy.households.values():
                        if h.get("persons", 0) > 0:
                            held += needs.clothes_held(config, h, GOOD)
                            full += h["persons"] * target * 1000
                    fill = held / full if full else 1.0
                    fills.append(fill)
                    under += 1 if fill < 0.6 else 0
                    reg = isl.regime.get("economy")
                    cell = regime_mills.setdefault(reg, [0, 0, 0])
                    cell[0] += 1
                    cell[1] += sum(
                        1 for f in isl.facilities if f.kind == MILL and f.built
                    )
                    cell[2] += len(active)
                ep = open_ep.get(i)
                if ep is not None:
                    if active:
                        ep["end"] = t
                        ep["back_owner"] = sorted(
                            {"p" if f.owner == OWNER_PRIVATE else "s" for f in active}
                        )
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
                                "p" if f.owner == OWNER_PRIVATE else "s"
                                for f in isl.facilities
                                if f.kind == MILL and not f.built
                            ]
                            vs = view_seen.get(i)
                            es = entry_seen.get(i)
                            ep["snaps"].append(
                                {
                                    "t": t,
                                    "cloth": market(isl, GOOD),
                                    "cotton": market(isl, "cotton"),
                                    "chem": market(isl, "chemicals"),
                                    "cotton_makers": sum(
                                        1
                                        for f in isl.facilities
                                        if f.built
                                        and not is_stopped(f)
                                        and "cotton" in fac.outputs_of(defs, f)
                                    ),
                                    "imports": imports(isl, t),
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
                elif not active and t >= EPISODE_FROM and mill_ids_before.get(i):
                    had_active = active_before.get(i, 0)
                    if had_active:
                        open_ep[i] = {
                            "island": i,
                            "start": t,
                            "planned": is_planned(isl, defs),
                            "regime": isl.regime.get("economy"),
                            "last_exit": next(
                                (e for e in reversed(out["exits"]) if e["island"] == i),
                                None,
                            ),
                            "snaps": [],
                        }
                active_before[i] = len(active)
                mill_ids_before[i] = ids
            if t % EVERY_WORLD == 0:
                out["world"].append(
                    {
                        "t": t,
                        "fill_median": _r(statistics.median(fills), 3)
                        if fills
                        else None,
                        "under60": under,
                        "islands": len(fills),
                        "mills_by_regime": regime_mills,
                    }
                )
            return rep

        game.engine.run_turn = run_turn
        return game

    active_before: dict[int, int] = {}
    mill_ids_before: dict[int, set] = {}
    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    for ep in open_ep.values():
        ep["end"] = None
        out["episodes"].append(ep)
    with open(f"{name}.wear.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(
        "simulate の戻り値",
        code,
        json.dumps(
            {
                "mills": len(out["mills"]),
                "exits": len(out["exits"]),
                "episodes": len(out["episodes"]),
                "world": out["world"][-1:] if out["world"] else None,
            },
            ensure_ascii=False,
        ),
    )
    return (
        0
        if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.wear.json")
        else 1
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
