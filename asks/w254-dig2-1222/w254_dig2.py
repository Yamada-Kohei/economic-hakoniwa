"""W-254（倒れた発電所の後の停電）の次の版を作る前の、記録だけの回し 2 回目。15 個の切り替えを
入にした最新の main の上で、電気の足りない島×ターンのわけを分け、足りないターンの前後 24＋12 ターンは
発電所・燃料の市場・商社を毎ターン記録する（読むだけで数え、計算は変えない）。

腕は 2 つ（--arm）:

- base: 15 個を入にし、電気料金の上限の見直し（GT-51、autoplan.power_cap_review）は切
- cap: 上限の見直しも入（見直しの命令がほかの政策に譲ったときの誤りを直した版）

書く物（{name}.dig.json）:

1. rows: 1 回目（w254-dig-1222）と同じ。市場経済の島で、電気の作れる量が買いたい量の 95% に届かない
   島×ターンごとの 1 行（量・値段・上限の様子・今ある発電所と止まったわけ・工事中・燃料の届き方・民営の
   参入が火力をどう見たか・建たないわけ）
2. series: 市場経済の島の電気の [ターン, 買いたい量, 作れる量, 売れた量, 値段の比, 上限の比]
3. capped・entries: 1 回目と同じ（FM-15 で断られた参入・民営の火力の参入）
4. win: 足りないターンの 24 ターン前から 12 ターン後まで、島ごとに毎ターンの
   [ターン, 足りないか, 値段の比, 上限の比, 買いたい量, 作れる量, 発電所, 石炭の市場, 燃料油の市場,
   石炭の商社, 燃料油の商社]。
   - 発電所: [番号, 持ち主(p 民営/s 国営), 作り方, 稼働率(1/1000), 止まったわけ, 石炭の在庫, 燃料油の在庫, 預金,
     借入, 次の作り方, 閉鎖・差し押さえの印]
   - 市場: [値段, 買いたい量, 売りに出た量, 約定した量]
   - 商社: 商社ごとの [番号, 向き, 狙う量 m, 持つ量 hold, 持っている量 held, 運ぶ途中 transit, わけ]
5. reviews: 火力発電所の作り方の見直し（12 ターンに 1 度）ごとの [ターン, 島, 番号, 今の作り方,
   作り方ごとの見込みの利益]。選べない作り方は出てこない
6. fired: 入にした 15 個のうち、記録に要る物が入になっているかの確かめ（値）

    python w254_dig2.py --scenario plan --seed 1 --turns 500 --name w254d2-base-plan-s1 --arm base

simulate を --gate --out つきで回す。終了コードは出力ができていれば 0。
"""

from __future__ import annotations

import json
import os
import sys
from collections import deque
from typing import Any

from hakoniwa_core import autoplan as ap
from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.defs.kinds import is_variant
from hakoniwa_core.economy.prices import construction_cost, initial_prices, unit_cost
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.modules import firms as firms_mod
from hakoniwa_core.trade import merchant
from hakoniwa_core.trade import traders as trade_traders
from hakoniwa_core.units import round_money

SWITCH = "autoplan.power_cap_review"
# 15 個の切り替え（switches-on3-1222 の入の腕と同じ）
SWITCHES: tuple[tuple[str, Any], ...] = (
    ("firms.receiver_awaits_cargo", True),
    ("trade.bloc_average_buyers", True),
    ("trade.order_funding", True),
    ("loans.pledge_keep_food", True),
    ("household.food_within_budget", True),
    ("power.owners_keep_food", True),
    ("firms.small_entry.enabled", True),
    ("household.food_share_pass", True),
    ("firms.closing_repay.enabled", True),
    ("firms.grid_hookup", True),
    ("founding.carried_inputs.chemicals", 30),
    ("housing.eviction.enabled", True),
    ("trade.reexport_unsold_imports", True),
    ("market.food_unmet_signal", True),
    ("firms.entry_spare", True),
)
ARMS = ("base", "cap")
BEFORE, AFTER = 24, 12  # 足りないターンの前と後に、毎ターン書くターン数
SHORT = 0.95  # 作れる量が買いたい量のこの割合に届かないターンを「足りない」と数える（測りの線 1 と同じ）
FUELS = ("coal", "fuel")


def _r(x: float | None, n: int = 3) -> float | None:
    return None if x is None else round(float(x), n)


def set_switch(raw: dict, path: str, value: Any) -> None:
    """game.yaml の値を 1 つ替える。名前が無い・型が違えば止める。"""
    keys = path.split(".")
    d = raw
    for k in keys[:-1]:
        d = d[k]
    if keys[-1] not in d:
        raise KeyError(path)
    if not isinstance(d[keys[-1]], type(value)):
        raise TypeError(f"{path}: {d[keys[-1]]!r} → {value!r}")
    d[keys[-1]] = value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def main(argv: list[str]) -> int:
    name, rest = take(argv, "--name")
    arm, rest = take(rest, "--arm")
    if not name or arm not in ARMS:
        raise SystemExit("--name と --arm base|cap が要る")
    out: dict[str, Any] = {
        "args": rest,
        "arm": arm,
        "switch": [SWITCH, arm == "cap"],
        "fired": {},
        "turns": 0,
        "cells": 0,  # 市場経済の島×ターン
        "rows": [],
        "series": {},
        "capped": {},
        "entries": [],
        "win": {},
        "reviews": [],
    }
    ring: dict[int, deque] = {}  # 島 → まだ書いていない直近 BEFORE ターンの記録
    until: dict[int, int] = {}  # 島 → このターンまでは書く
    entry = firms_mod.EntryExit
    views: dict[int, dict] = {}  # 島 → そのターンの民営の参入の火力の見方
    who: list[str | None] = [None]  # いま _try_enter の工場の回の中か
    env_of: dict[int, tuple] = {}  # 島 → 参入の見込みを出す値（そのターン。初めて要った時に作る）
    seen_capped: set[tuple] = set()
    names: dict[int, tuple[str, str]] = {}  # 作り方の辞書の id → (施設, 作り方)

    def market_economy(island) -> bool:
        return island.regime.get("economy") == "market"

    def record(island, good):
        return next((m for m in island.markets if m.good == good), None)

    def env(island, ctx) -> tuple:
        got = env_of.get(island.id)
        if got is not None and got[0] == ctx.turn:
            return got[1]
        defs, config = ctx.defs, ctx.config
        settings = config.get("firms")
        rates = firms_mod.freight_rates.facility_rates(island, defs, config)
        value = (
            firms_mod.average_prices(island, settings["price_turns"]),
            island.economy.average_wage,
            sum(rates.values()) // len(rates) if rates else 0,
            entry._capacity(island, ctx),
            entry._capacity(island, ctx, "inputs"),
            entry._threshold(island, ctx),
        )
        env_of[island.id] = (ctx.turn, value)
        return value

    def estimate(island, ctx, kind, rname, prices) -> float:
        """見込みの利益率（_try_enter と同じ式。設備投資補助は見ない）。"""
        _, wage, typical, _, _, _ = env(island, ctx)
        base = env(island, ctx)[0]
        capital = round_money(construction_cost(ctx.defs, kind, base, wage))
        return ctx.formula("entry_return")(island, ctx, kind, rname, prices, typical, capital)

    def thermal_view(self, island, ctx) -> dict[str, dict]:
        defs, config = ctx.defs, ctx.config
        settings = config.get("firms")
        power = config.get("power.good")
        prices, wage, _, capacity, uses, need = env(island, ctx)
        fin = island.economy.finance
        shortages, demand = fin.get("shortages", {}), fin.get("demand", {})
        busy = entry._pipeline(island, ctx)
        supplied = entry._supplied(island, ctx)
        coming = entry._coming(island, ctx)
        on_sale = {g for g, h in fin.get("supply", {}).items() if any(h)}
        want = list(demand.get(power, []))
        rows: dict[str, dict] = {}
        for kind, fdef in sorted(defs.facilities.items()):
            for rname, recipe in sorted(fdef["recipes"].items()):
                if is_variant(rname, recipe) or power not in recipe["outputs"]:
                    continue
                if not recipe.get("inputs"):
                    continue  # 燃料を使う発電所だけ
                row: dict[str, Any] = {"private": firms_mod.private_allowed(defs, island, kind)}
                rows[f"{kind}:{rname}"] = row
                if not row["private"]:
                    continue
                qty = recipe["outputs"][power]
                cost = unit_cost(defs, config, kind, recipe, prices, wage)
                fill = entry._fill(recipe, shortages, demand, capacity, prices, cost, settings)
                est = estimate(island, ctx, kind, rname, prices)
                # 上限が見直しの値（この作り方の原価で）まで上がり、値段もそこまで上がったとしたら
                raised = dict(prices)
                goal = int(cost * settings["cost_ratio"] * ap.POWER_CAP_ROOM)
                raised[power] = max(prices.get(power, 0), goal)
                fill_cf = 0.0
                if want:
                    fill_cf = min(1.0, sum(want) / len(want) / (capacity.get(power, 0) + qty))
                est_cf = estimate(island, ctx, kind, rname, raised)
                materials = defs.facilities[kind]["construction"].get("materials", {})
                own = set(fac.own_materials(defs, kind, rname))
                site = self._site(island, ctx, kind, rname)
                hist = list(shortages.get(power, []))
                gap = settings["entry_gap"] * qty
                row.update(
                    problem=fac.recipe_problem(defs, island, kind, rname),
                    busy=bool(busy & set(recipe["outputs"])),
                    price=_r(prices.get(power, 0) / cost if cost else None),
                    cost=cost,
                    hits=sum(1 for x in hist if x >= gap),
                    fill=_r(fill),
                    est=_r(est, 4),
                    need=_r(need, 4),
                    missing=sorted(set(recipe["inputs"]) - supplied - coming),
                    short=entry._inputs_short(recipe, shortages, settings),
                    capped=orig_capped(island, ctx, recipe, capacity, uses, demand, {}),
                    fill_cf=_r(fill_cf),
                    est_cf=_r(est_cf, 4),
                    materials=sorted(set(materials) - supplied - on_sale - own),
                    site=site if isinstance(site, str) else "ok",
                )
        return rows

    orig_capped = entry._inputs_capped
    orig_try = entry._try_enter

    def inputs_capped(island, ctx, recipe, capacity, uses, demand, expandable):
        good = orig_capped(island, ctx, recipe, capacity, uses, demand, expandable)
        key = names.get(id(recipe))
        if good is not None and who[0] and key is not None:
            once = (ctx.turn, island.id, key, good)
            if once not in seen_capped:
                seen_capped.add(once)
                config = ctx.config
                settings = config.get("firms")
                prices, wage, _, cap, _, need = env(island, ctx)
                shortages = island.economy.finance.get("shortages", {})
                cost = unit_cost(ctx.defs, config, key[0], recipe, prices, wage)
                fill = entry._fill(recipe, shortages, demand, cap, prices, cost, settings)
                viable = fill > 0 and estimate(island, ctx, *key, prices) * fill > need
                offers = merchant.offers(island, ctx.defs, config, ctx.turn)
                source = (
                    "imp"
                    if good in trade_traders.imported(island, config)
                    else "made"
                    if good in entry._made(island, ctx)
                    else "mer"
                    if good in {g for g, _, _ in offers}
                    else "other"
                )
                economy = island.regime.get("economy")
                row = out["capped"].setdefault(
                    f"{economy}|{key[0]}:{key[1]}|{good}|{source}", [0, 0]
                )
                row[0] += 1
                row[1] += bool(viable)
        return good

    entry._inputs_capped = staticmethod(inputs_capped)

    def try_enter(self, island, ctx, blocks, shops=None):
        if shops is True:
            return orig_try(self, island, ctx, blocks, shops)
        power = ctx.config.get("power.good")
        view = None
        if market_economy(island):
            old = views.get(island.id)
            if old is None or old["turn"] != ctx.turn:
                m = record(island, power)
                if m is not None and m.demand > 0 and m.supply < m.demand * 0.97:
                    view = {
                        "turn": ctx.turn,
                        "rows": thermal_view(self, island, ctx),
                        "blocks": [],
                    }
                    views[island.id] = view
            else:
                view = old
        count = len(blocks)
        before = {f.id for f in island.facilities}
        who[0] = "enter"
        try:
            entered = orig_try(self, island, ctx, blocks, shops)
        finally:
            who[0] = None
        if view is not None:
            for value, kind, reason, _ in blocks[count:]:
                recipes = ctx.defs.facilities[kind]["recipes"].values()
                if any(power in r["outputs"] for r in recipes):
                    view["blocks"].append([kind, reason, _r(value, 4)])
        if entered:
            for f in island.facilities:
                if f.id not in before and power in fac.recipe_of(ctx.defs, f)["outputs"]:
                    economy = island.regime.get("economy")
                    out["entries"].append([ctx.turn, island.id, economy, f.kind, f.recipe])
        return entered

    entry._try_enter = try_enter

    orig_profits = entry._recipe_profits

    def recipe_profits(island, ctx, f, *args, **kwargs):
        got = orig_profits(island, ctx, f, *args, **kwargs)
        if ctx.config.get("power.good") in fac.recipe_of(ctx.defs, f)["outputs"]:
            out["reviews"].append([ctx.turn, island.id, f.id, f.recipe, dict(got)])
        return got

    entry._recipe_profits = staticmethod(recipe_profits)

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for path_, value in SWITCHES:
            set_switch(game.config.raw, path_, value)
            out["fired"][path_] = game.config.get(path_)
        set_switch(game.config.raw, SWITCH, arm == "cap")
        defs, config = game.defs, game.config
        power = config.get("power.good")
        for kind, fdef in defs.facilities.items():
            for rname, recipe in fdef["recipes"].items():
                names[id(recipe)] = (kind, rname)
        run = game.engine.run_turn

        def cap_view(island, init: int) -> dict[str, Any]:
            """標準の計画の上限の見直し（autoplan._power_cap_review）と同じ見方。"""
            floor = int(init * ap.POWER_CAP)
            cap = island.policy.price_cap.get(power)
            seen = island.ext.get(ap.POWER_CAP_KEY)
            cost = ap._thermal_cost(island, defs, config, power)
            target = None
            if cost is not None:
                goal = int(cost * config.get("firms.cost_ratio") * ap.POWER_CAP_ROOM)
                target = max(floor, goal)
            if cap is None:
                state = "none"
            elif seen and cap == seen[1]:
                state = "reviewed" if cap != floor else "floor"
            else:
                state = "floor" if cap == floor else "other"
            return {
                "state": state,
                "cap": _r(cap / init if cap else None),
                "seen": [seen[0], _r(seen[1] / init)] if seen else None,
                "target": _r(target / init if target else None),
                "short": bool(cap) and ap._short_at_cap(island, config, power, cap),
                "site": ap._power_site(island, defs, power),
            }

        def plants(island) -> tuple[dict, dict, list]:
            groups: dict[str, list] = {}  # 種類:作り方:持ち主 → [数, 全力, 傷みを引いた全力]
            lost: dict[str, int] = {}  # 止まったわけ → 出なかった量（傷みを引いた全力 − 作った量）
            sites: list = []
            for f in island.facilities:
                recipe = defs.facilities[f.kind]["recipes"].get(f.recipe, {})
                if power not in recipe.get("outputs", {}):
                    continue
                if not f.built:
                    sites.append(
                        [
                            f.owner,
                            f.kind,
                            f.recipe,
                            f.progress,
                            fac.total_progress(defs, f),
                            int(f.ext.get("stalled_turns", 0) or 0),
                        ]
                    )
                    continue
                full = fac.outputs_of(defs, f).get(power, 0)
                able = fac.scale(full, fac.equipment_cap(f))
                made = fac.scale(full, f.operating_rate)
                key = f"{f.kind}:{f.recipe}:{f.owner}"
                row = groups.setdefault(key, [0, 0, 0])
                row[0] += 1
                row[1] += full
                row[2] += able
                gone = (
                    "closing"
                    if "closing" in f.economy
                    else "foreclosed"
                    if "foreclosed" in f.economy
                    else f.status or "-"
                )
                if able > made:
                    k = f"{f.kind}|{f.owner}|{gone}"
                    lost[k] = lost.get(k, 0) + able - made
            return groups, lost, sites

        def fuels(island, turn: int) -> dict[str, dict]:
            made = ap._made(island, defs)
            imported = trade_traders.imported(island, config)
            offered = {g for g, _, _ in merchant.offers(island, defs, config, turn)}
            res = {}
            for g in FUELS:
                items = [
                    it
                    for f in trade_traders.traders_of(island, config)
                    if (it := trade_traders.goods_of(f).get(g))
                ]
                m = record(island, g)
                res[g] = {
                    "made": g in made,
                    "imp": g in imported,
                    "mer": g in offered,
                    "aim": sum(it.get("m", 0) or 0 for it in items),
                    "held": sum((it.get("held") or [0])[0] or 0 for it in items),
                    "why": sorted({str(it.get("why")) for it in items if it.get("why")})[:2],
                    "mkt": None if m is None else [m.price, m.demand, m.supply, m.volume],
                }
            return res

        def plant_rows(island) -> list:
            books = {b.facility: (b.deposit, b.debt) for b in island.books}
            rows = []
            for f in sorted(island.facilities, key=lambda f: f.id):
                recipes = defs.facilities[f.kind]["recipes"]
                recipe = recipes.get(f.recipe, {})
                if power not in recipe.get("outputs", {}) or not recipe.get("inputs"):
                    continue
                if not f.built:
                    done = fac.total_progress(defs, f)
                    rows.append([f.id, f.owner[0], f.recipe, "site", f.progress, done])
                    continue
                mark = "closing" if "closing" in f.economy else ""
                mark = "foreclosed" if "foreclosed" in f.economy else mark
                coal, fuel = (sum(q for _, q in f.stock.get(g, ())) for g in FUELS)
                money = books.get(f.id, (None, None))
                nxt = f.ext.get(fac.RECIPE_NEXT)
                rows.append(
                    [
                        f.id,
                        f.owner[0],
                        f.recipe,
                        f.operating_rate,
                        f.status,
                        coal,
                        fuel,
                        *money,
                        nxt,
                        mark,
                    ]
                )
            return rows

        def trader_rows(island, good: str) -> list:
            rows = []
            for f in trade_traders.traders_of(island, config):
                it = trade_traders.goods_of(f).get(good)
                if it:
                    held = (it.get("held") or [0])[0] or 0
                    why = it.get("why")
                    row = [f.id, it.get("dir"), it.get("m", 0), it.get("hold"), held]
                    rows.append([*row, it.get("transit", 0), None if why is None else str(why)])
            return rows

        def market_row(island, good: str) -> list | None:
            m = record(island, good)
            return None if m is None else [m.price, m.demand, m.supply, m.volume]

        def window(island, turn: int, short: bool, line: list) -> None:
            """足りないターンの前後だけを win に書く（前の BEFORE ターンは輪にためておく）。"""
            plants_ = plant_rows(island)
            if not plants_ and not short:
                return
            row = [turn, int(short), *line, plants_]
            row += [market_row(island, g) for g in FUELS]
            row += [trader_rows(island, g) for g in FUELS]
            book = out["win"].setdefault(str(island.id), []) if short else None
            if short:
                book.extend(ring.pop(island.id, ()))
                until[island.id] = turn + AFTER
            if turn <= until.get(island.id, -1):
                out["win"][str(island.id)].append(row)
            else:
                ring.setdefault(island.id, deque(maxlen=BEFORE)).append(row)

        def run_turn(world):
            env_of.clear()
            seen_capped.clear()
            report = run(world)
            out["turns"] += 1
            turn = world.turn
            for island in world.islands.values():
                if not island.has_economy or not market_economy(island):
                    continue
                out["cells"] += 1
                m = record(island, power)
                if m is None or m.demand <= 0:
                    continue
                init = initial_prices(defs, config, base_resources(island)).get(power, 0)
                if init <= 0:
                    continue
                cap = island.policy.price_cap.get(power)
                price = _r(island.economy.prices.get(power, 0) / init)
                out["series"].setdefault(str(island.id), []).append(
                    [turn, m.demand, m.supply, m.volume, price, _r(cap / init if cap else 0)]
                )
                short = m.supply < m.demand * SHORT
                line = [price, _r(cap / init if cap else 0), m.demand, m.supply]
                window(island, turn, short, line)
                if not short:
                    continue
                groups, lost, sites = plants(island)
                view = views.get(island.id)
                fresh = view is not None and view["turn"] == turn
                block = island.economy.finance.get("entry_block") or {}
                out["rows"].append(
                    {
                        "t": turn,
                        "i": island.id,
                        "q": [m.demand, m.supply, m.volume],
                        "price": price,
                        "cap": cap_view(island, init),
                        "plants": groups,
                        "lost": lost,
                        "sites": sites,
                        "fuel": fuels(island, turn),
                        "entry": view["rows"] if fresh else None,
                        "blocks": view["blocks"] if fresh else None,
                        "top": [block.get("facility"), block.get("reason")],
                    }
                )
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.dig.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    wanted = [f"{name}.json", f"{name}.dig.json"]
    print("simulate の戻り値", code, "足りない島×ターン", len(out["rows"]), "／", out["cells"])
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
