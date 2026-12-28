"""商社が、島で売れている輸入の仕入れを止めない決まり（FX-111、trade.steady_import、台帳 W-364）の測り。
商社の輸入の止まり・商社の倒産・電気の足りない島×ターンのわけ・火力発電所が閉じるまでの決算を、読むだけで
数える（計算は変えない）。

腕は 4 つ（--arm）。どれも main の既定（2026-12-22 に入にした 15 個は入）の上で、切り替え 2 つだけを替える:

- off: 2 つとも切
- steady: 売れている輸入の仕入れを続ける（FX-111、trade.steady_import）だけ入。**合否はこの腕**
- mid: 150 ターン目までは切、151 ターン目から steady と同じ（動いている世界で入にした形。記録だけ）
- both: steady ＋ 電気料金の上限の見直し（GT-51、autoplan.power_cap_review）も入（記録だけ。台帳 9b の W-254）

書く物（{name}.dig.json）:

1. rows: 市場経済の島で、電気の作れる量が買いたい量の 95% に届かない島×ターンごとの 1 行（量・値段・上限の様子・
   今ある発電所と止まったわけ・工事中・燃料の届き方・民営の参入が火力をどう見たか・建たないわけ）
2. series: 市場経済の島の電気の [ターン, 買いたい量, 作れる量, 売れた量, 値段の比, 上限の比, 新しい火力の原価の比,
   燃料を使う発電所の力, 使わない発電所の力]（比はどれも初めの値段に対する比。力は傷みを引いた全力）
3. capped・entries: FM-15 で断られた参入・民営の火力の参入
4. win: 足りないターンの 24 ターン前から 12 ターン後まで、島ごとに毎ターンの
   [ターン, 足りないか, 値段の比, 上限の比, 買いたい量, 作れる量, 発電所, 石炭の市場, 燃料油の市場,
   石炭の商社, 燃料油の商社]。
   - 発電所: [番号, 持ち主(p 民営/s 国営), 作り方, 稼働率(1/1000), 止まったわけ, 石炭の在庫, 燃料油の在庫, 預金,
     借入, 次の作り方, 閉鎖・差し押さえの印]
   - 市場: [値段, 買いたい量, 売りに出た量, 約定した量]
   - 商社: 商社ごとの [番号, 向き, 狙う量 m, 持つ量 hold, 持っている量 held, 運ぶ途中 transit, わけ]
5. reviews: 火力発電所の作り方の見直しごとの [ターン, 島, 番号, 今の作り方, 作り方ごとの見込みの利益]
6. closings: 市場経済・混合経済の島の火力発電所が閉鎖に入った・差し押さえられた・消えたとき、その前の 18 ターンの
   [ターン, 稼働率, わけ, 売り値の比, 電気の値段の比, 石炭の値段, 決算の 8 項目（CLOSE_ITEMS の順）, 預金, 借入,
   赤字の続いたターン, 動かないターン]
7. imports: "体制|50 ターンの区切り|財" → [商社の荷が売れた商社×ターン, うち持つ量 0（仕入れを止めた）, 止まりの始まり,
   買いたい量, 売りに出た量, 約定した量, 値段 × 買いたい量]（市場経済・混合経済の島の、商社が輸入の向きで扱う財。
   量と値段の 4 つは島×ターンに 1 回）。**線 1**
8. traders: "体制|50 ターンの区切り" → [商社×ターン, 預金の和, 借入の和, 倒産, 閉鎖]。**線 5 は倒産**
9. jobless: "体制|50 ターンの区切り" → [島×ターン, 失業率 20% 超え, 失業率の和]（W-331 の波の見張り）
10. by_turn: 毎ターンの [ターン, 実質 GDP の和, 人口, 物価指数の平均, 商社の荷が売れた商社×財, うち仕入れを止めた数,
    商社の倒産]（mid の切り替えの直後を見る）
11. real_gdp・population・cpi_mean（線 3・4）と、power・log_kinds・unmet_* など（参考）: 測り w254-power-cap-1221 の
    台本と同じ数え方

    python w364_dig.py --scenario plan --seed 1 --turns 500 --name w364-steady-full-plan-s1 --arm steady

simulate を --gate --out つきで回す（線 2 の崩れは関門の出力）。終了コードは出力ができていれば 0。
"""

from __future__ import annotations

import json
import os
import sys
from collections import deque
from typing import Any

from hakoniwa_core import autoplan as ap
from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger as money_ledger
from hakoniwa_core import simulate
from hakoniwa_core.defs.kinds import is_variant
from hakoniwa_core.economy import banks, books
from hakoniwa_core.economy.prices import construction_cost, initial_prices, unit_cost
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.modules import firms as firms_mod
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.trade import merchant
from hakoniwa_core.trade import traders as trade_traders
from hakoniwa_core.units import round_money

CAP_SWITCH = "autoplan.power_cap_review"
STEADY_SWITCH = "trade.steady_import"
ARMS: dict[str, tuple[bool, bool]] = {  # 腕 → (上限の見直し, 仕入れを続ける)
    "off": (False, False),
    "steady": (False, True),
    "mid": (False, False),  # MID_TURN ターン目の後に steady と同じにする
    "both": (True, True),
}
# 既定で入のはずの 15 個（main 54c34c24a）。違う版に当てたら止める
EXPECTED: tuple[tuple[str, Any], ...] = (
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
    ("firms.refinery_cracking", True),
    ("market.fertilizer_gain_limit", True),
    ("firms.recipe_steady_inputs", True),
)
MID_TURN = 150  # mid の腕が切で回すターン数
THERMAL = "thermal_power_plant"
BLOCK = 50  # imports・traders・jobless の区切りのターン数
CLOSE_TURNS = 18  # 閉鎖の前に残すターン数
CLOSE_ITEMS = (
    books.SALES,
    books.PURCHASES,
    books.WAGES,
    books.ELECTRICITY,
    books.FREIGHT,
    books.INVENTORY,
    books.DEPRECIATION,
    books.INTEREST,
)
BEFORE, AFTER = 24, 12  # 足りないターンの前と後に、毎ターン書くターン数
SHORT = 0.95  # 作れる量が買いたい量のこの割合に届かないターンを「足りない」と数える（測りの線 1 と同じ）
FUELS = ("coal", "fuel")


# --- 参考の欄の部品（unmet_reference.py と同じ） -------------------------------------------------

UNMET_TOP = {
    "food": ("household",),
    "hh_other": ("household",),
    "inputs": ("factory",),
    "build": ("factory", "equipment"),
    "repair": ("factory", "equipment"),
    "fac_other": ("factory",),
}
TAILS = (20, 50)  # 裾: 買えなかった割合がこの % 以上の島×ターン（境目は仮）
UNMET_KEYS = (
    "unmet_sum",
    "unmet_n",
    "unmet_tail20",
    "unmet_tail50",
    "unmet_want_real",
    "unmet_got_real",
    "unmet_islands",
)


def _add(d: dict, k: Any, v: float) -> None:
    d[k] = d.get(k, 0) + v


class Unmet:
    def __init__(self, market: Any) -> None:
        self.market = market
        # 戻り値の dict の id → (その dict, {分け: [注文した量, 約定した量]})。毎ターンの初めに空にする
        self.side: dict[int, tuple] = {}
        self.out: dict[str, dict] = {k: {} for k in UNMET_KEYS}

    def install(self) -> None:
        market = self.market
        original = market._by_group
        side = self.side
        kinds = {market.FACILITY: "inputs", market.SITE: "build", market.REPAIR: "repair"}

        def by_group(config, orders, filled, result=None):
            if result is None:
                res = original(config, orders, filled)
            else:
                res = original(config, orders, filled, result)
            cats: dict[str, list[int]] = {}
            for k, (order, party) in enumerate(orders):
                if party.clearance or party.fuel_reserve or party.stockpile or party.export_plan:
                    continue
                g = market.party_group(config, party)
                if g == market.GROUP_HOUSEHOLD:
                    cat = "hh"
                elif g in (market.GROUP_PRIVATE, market.GROUP_STATE):
                    cat = "public" if party.public else kinds.get(party.kind, "fac_other")
                else:
                    continue
                row = cats.setdefault(cat, [0, 0])
                row[0] += order.quantity
                row[1] += filled[k] if k < len(filled) else 0
            side[id(res)] = (res, cats)
            return res

        market._by_group = by_group
        # #959（main 591e1a6c）から、市場の記録の buyers は _by_group の戻り値そのものでなく、買えずに
        # 残った量を足した別の dict になる（_with_left_out）。数える物は同じなので、そのまま引き継ぐ
        late = getattr(market, "_with_left_out", None)
        if late is None:
            return

        def with_left_out(island, good, groups, *added):
            res = late(island, good, groups, *added)
            got = side.get(id(groups))
            if got is not None and got[0] is groups:
                side[id(res)] = (res, got[1])
            return res

        market._with_left_out = with_left_out

    def new_turn(self) -> None:
        self.side.clear()

    def island(self, island: Any, key: str, start: dict, food_goods: set[str]) -> None:
        out = self.out
        _add(out["unmet_islands"], key, 1)
        vals: dict[str, list[float]] = {}
        for m in island.markets:
            got = self.side.get(id(m.buyers))
            if got is None or got[0] is not m.buyers:
                continue
            price0 = start.get(m.good) or m.price
            for cat, (want, bought) in got[1].items():
                if cat == "hh":
                    cat = "food" if m.good in food_goods else "hh_other"
                for c in (cat, *UNMET_TOP.get(cat, ())):
                    row = vals.setdefault(c, [0.0, 0.0])
                    row[0] += want * price0
                    row[1] += bought * price0
        for c, (want_v, got_v) in vals.items():
            if want_v <= 0:
                continue
            share = max(0.0, want_v - got_v) / want_v
            k2 = f"{c}|{key}"
            _add(out["unmet_sum"], k2, share)
            _add(out["unmet_n"], k2, 1)
            _add(out["unmet_want_real"], k2, want_v)
            _add(out["unmet_got_real"], k2, got_v)
            for tail in TAILS:
                if share * 100 >= tail:
                    _add(out[f"unmet_tail{tail}"], k2, 1)


# --- 数え ---------------------------------------------------------------------------------------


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
    old = d[keys[-1]]
    number = all(isinstance(x, int | float) and not isinstance(x, bool) for x in (old, value))
    if not number and not isinstance(old, type(value)):  # 0 → 0.01 のように、数は数へ替えてよい
        raise TypeError(f"{path}: {old!r} → {value!r}")
    d[keys[-1]] = value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def group_of(island: Any) -> str:
    economy = island.regime.get("economy")
    return economy if economy in ("market", "mixed", "planned") else "other"


def main(argv: list[str]) -> int:
    name, rest = take(argv, "--name")
    arm, rest = take(rest, "--arm")
    if not name or arm not in ARMS:
        raise SystemExit("--name と --arm off|steady|mid|both が要る")
    turns_arg, _ = take(rest, "--turns")
    half = int(turns_arg) // 2 if turns_arg else 0
    out: dict[str, Any] = {
        "args": rest,
        "arm": arm,
        "switches": {},
        "turns": 0,
        "cells": 0,  # 市場経済の島×ターン
        "rows": [],
        "series": {},
        "capped": {},
        "entries": [],
        "win": {},
        "reviews": [],
        "closings": [],
        "imports": {},
        "traders": {},
        "jobless": {},
        "by_turn": [],
        # ここから下は 1 回目の測りの台本（w254_probe.py）と同じ数え方
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "log_kinds": {},
        "power": {},  # "体制|全部か後半" → {数えの名前: 値}
        "cap_max": {},  # 体制 → 上限の初めの値段に対する比の一番大きい値
        "thermal_end": {},  # "体制|private か state" → 最後のターンの火力の数
    }
    gdp_history: list[float] = []
    ref = Unmet(market_mod)
    ref.install()
    prices0: dict[int, dict] = {}
    plant_ring: dict[tuple[int, int], deque] = {}  # (島, 番号) → 直近 CLOSE_TURNS ターンの決算
    plant_mark: dict[tuple[int, int], str] = {}  # (島, 番号) → 前のターンの印
    held_before: set[tuple[int, int, str]] = set()  # 前のターンに仕入れていた (島, 商社, 財)
    now = [0, 0, 0]  # このターンの、荷が売れた商社×財・うち仕入れを止めた数・商社の倒産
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
        for path_, value in EXPECTED:
            if game.config.get(path_) != value:
                raise SystemExit(
                    f"土台が違う: {path_} = {game.config.get(path_)!r}（{value!r} のはず）"
                )
        for path_, value in zip((CAP_SWITCH, STEADY_SWITCH), ARMS[arm], strict=True):
            set_switch(game.config.raw, path_, value)
            out["switches"][path_] = game.config.get(path_)
        defs, config = game.defs, game.config
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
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

        def add_power(key: str, k: str, v: float) -> None:
            _add(out["power"].setdefault(key, {}), k, v)

        def official(island, turn: int) -> tuple[float, float, float]:
            """1 回目の測りの台本と同じ数え（体制ごとの電気・ログ・飢え・参考の欄）。
            (実質 GDP, 人口, 物価指数) を返す。"""
            s = island.stats
            grp = group_of(island)
            if island.id not in prices0:
                prices0[island.id] = initial_prices(defs, config, island.resources)
            plan_grp = "planned" if grp == "planned" else "other"
            ref.island(island, f"{plan_grp}|{period(turn)}", prices0[island.id], food_goods)
            for entry_ in island.log:
                _add(out["log_kinds"], entry_.kind, 1)
                args = entry_.args or {}
                if args.get("facility") == THERMAL and entry_.kind in (
                    "private_entry",
                    "facility_bankrupt",
                    "facility_closing",
                    "facility_closed",
                ):
                    add_power(f"{grp}|all", f"thermal_{entry_.kind}", 1)
                if entry_.kind == "price_cap_set" and args.get("good") == power:
                    add_power(f"{grp}|all", "cap_set", 1)
            init = initial_prices(defs, config, base_resources(island)).get(power, 0)
            m = record(island, power)
            cap = island.policy.price_cap.get(power)
            for seg in ("all", "late") if turn > half else ("all",):
                key = f"{grp}|{seg}"
                add_power(key, "cells", 1)
                if m is not None and m.demand > 0:
                    add_power(key, "demand_cells", 1)
                    if m.supply < m.demand * SHORT:
                        add_power(key, "cap_short", 1)
                    if m.volume < m.demand * SHORT:
                        add_power(key, "unmet", 1)
                if init > 0:
                    add_power(key, "price_ratio", island.economy.prices.get(power, 0) / init)
                    if cap:
                        add_power(key, "capped", 1)
                        add_power(key, "cap_ratio", cap / init)
                        if cap > int(init * ap.POWER_CAP):
                            add_power(key, "cap_raised", 1)
            if init > 0 and cap:
                out["cap_max"][grp] = max(out["cap_max"].get(grp, 0.0), cap / init)
            for f in island.facilities:
                if f.kind == THERMAL and f.built:
                    _add(thermal, f"{grp}|{f.owner}", 1)
            out["starved"] += int(s.get("population.starved", 0) or 0)
            cpi = float(s.get("cpi", 0) or 0)
            real = float(s.get("gdp", 0) or 0) * 100.0 / cpi if cpi else 0.0
            return real, sum(tile.population for tile in island.tiles), cpi

        thermal: dict[str, int] = {}

        def trade_view(island, turn: int) -> None:
            """商社の輸入の止まり（FX-111）と、商社のお金。"""
            grp = group_of(island)
            block = (turn - 1) // BLOCK * BLOCK + 1
            markets = {m.good: m for m in island.markets}
            seen: set[str] = set()
            books_ = out["traders"].setdefault(f"{grp}|{block}", [0, 0, 0, 0, 0])
            for f in trade_traders.traders_of(island, config):
                entity = trade_traders.entity_of(config, f)
                books_[0] += 1
                books_[1] += money_ledger.money(island, entity)
                books_[2] += banks.debt_of(island, entity)
                for good, item in trade_traders.goods_of(f).items():
                    key = (island.id, f.id, good)
                    before = key in held_before
                    held_before.discard(key)
                    if item.get("dir") != trade_traders.IMPORT:
                        continue
                    if item.get("hold"):
                        held_before.add(key)
                    m = markets.get(good)
                    if m is None or m.demand <= 0:
                        continue
                    row = out["imports"].setdefault(f"{grp}|{block}|{good}", [0] * 7)
                    if good not in seen:
                        seen.add(good)
                        row[3] += m.demand
                        row[4] += m.supply
                        row[5] += m.volume
                        row[6] += m.demand * m.price // 1000
                    sold = (m.sellers or {}).get("trader", (0, 0))[1]
                    if sold > 0:
                        row[0] += 1
                        now[0] += 1
                        if not item.get("hold"):
                            row[1] += 1
                            row[2] += before
                            now[1] += 1
            for entry_ in island.log:
                if (entry_.args or {}).get("facility") == "trading":
                    books_[3] += entry_.kind == "facility_bankrupt"
                    now[2] += entry_.kind == "facility_bankrupt"
                    books_[4] += entry_.kind == "facility_closed"

        def plant_books(island, turn: int, init: int) -> None:
            """火力発電所の決算を CLOSE_TURNS ターンためておき、閉鎖に入る・差し押さえられる・
            消えるときに書く。"""
            items = {b.facility: b for b in island.books}
            price = _r(island.economy.prices.get(power, 0) / init) if init > 0 else None
            coal = island.economy.prices.get("coal", 0)
            alive = set()
            for f in island.facilities:
                if f.kind != THERMAL or not f.built:
                    continue
                key = (island.id, f.id)
                alive.add(key)
                mark = (
                    "foreclosed"
                    if "foreclosed" in f.economy
                    else "closing"
                    if "closing" in f.economy
                    else ""
                )
                b = items.get(f.id)
                ask = (f.economy.get("ask") or {}).get(power)
                rows = plant_ring.setdefault(key, deque(maxlen=CLOSE_TURNS))
                rows.append(
                    [
                        turn,
                        f.operating_rate,
                        f.status,
                        _r(ask / init) if ask and init > 0 else None,
                        price,
                        coal,
                        *((b.items.get(k, 0) for k in CLOSE_ITEMS) if b else (0,) * 8),
                        b.deposit if b else None,
                        b.debt if b else None,
                        f.economy.get("loss_streak", 0),
                        f.economy.get("idle_turns", 0),
                    ]
                )
                if mark and mark != plant_mark.get(key, ""):
                    close_row(island, turn, f.id, mark, [f.owner, f.recipe])
                plant_mark[key] = mark
            for key in [k for k in plant_ring if k[0] == island.id and k not in alive]:
                close_row(island, turn, key[1], "gone", None)
                plant_ring.pop(key)
                plant_mark.pop(key, None)

        def close_row(island, turn: int, fid: int, how: str, what: list | None) -> None:
            grp = group_of(island)
            rows = list(plant_ring[(island.id, fid)])
            out["closings"].append([turn, island.id, grp, fid, how, what, rows])

        def able_of(island) -> tuple[int, int]:
            """燃料を使う発電所と使わない発電所の、傷みを引いた全力の和。"""
            burn = free = 0
            for f in island.facilities:
                recipe = defs.facilities[f.kind]["recipes"].get(f.recipe, {})
                if not f.built or power not in recipe.get("outputs", {}):
                    continue
                able = fac.scale(fac.outputs_of(defs, f).get(power, 0), fac.equipment_cap(f))
                if recipe.get("inputs"):
                    burn += able
                else:
                    free += able
            return burn, free

        def run_turn(world):
            env_of.clear()
            seen_capped.clear()
            ref.new_turn()
            thermal.clear()
            now[:] = [0, 0, 0]
            if arm == "mid" and world.turn == MID_TURN:
                set_switch(config.raw, STEADY_SWITCH, True)
                out["switches"][STEADY_SWITCH] = f"{MID_TURN + 1} ターン目から入"
            report = run(world)
            out["turns"] += 1
            turn = world.turn
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                real, people, cpi = official(island, turn)
                gdp += real
                pop += people
                if cpi:
                    cpi_sum += cpi
                    n += 1
                grp = group_of(island)
                jobless = float(island.stats.get("unemployment", 0) or 0)
                block = (turn - 1) // BLOCK * BLOCK + 1
                row_ = out["jobless"].setdefault(f"{grp}|{block}", [0, 0, 0.0])
                row_[0] += 1
                row_[1] += jobless > 0.2
                row_[2] += jobless
                if grp != "planned":
                    trade_view(island, turn)
                    base0 = initial_prices(defs, config, base_resources(island))
                    plant_books(island, turn, base0.get(power, 0))
            out["thermal_end"] = dict(thermal)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            out["by_turn"].append([turn, round(gdp), int(pop), _r(out["cpi_mean"], 2), *now])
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
                cost = ap._thermal_cost(island, defs, config, power)
                out["series"].setdefault(str(island.id), []).append(
                    [
                        turn,
                        m.demand,
                        m.supply,
                        m.volume,
                        price,
                        _r(cap / init if cap else 0),
                        _r(cost / init if cost else None),
                        *able_of(island),
                    ]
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
    out.update(ref.out)
    with open(f"{name}.dig.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    wanted = [f"{name}.json", f"{name}.dig.json"]
    print("simulate の戻り値", code, "足りない島×ターン", len(out["rows"]), "／", out["cells"])
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
