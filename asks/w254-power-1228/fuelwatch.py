"""発電所の燃料の備えと、備えの買い足しの様子・国の倉庫の燃料・技術者の席の空きを数える（読むだけ。計算は変えない）。

数えるのは、市場の段の終わり（備えの買い足しが済み、次のターンに使う前）。区切りは 50 ターン。

piles: "体制|区切り|燃料|島の作り手（made か none）" → [火力発電所×ターン, 備えの月数の和, 0.5 か月分に届かない数,
  0.99 か月分に届かない数（次のターンに全部は動けない）, 1.05 か月分に届かない数, 2 か月分に届かない数]
restock: "体制|区切り|燃料|島の作り手|わけ" → 火力発電所×ターン（わけは full = 目標まである・filled = 1 か月分以上買えた・
  funds・supply・price = 買えなかったわけ・part = そのほか）
state: "体制|区切り|燃料" → [燃料を使う火力発電所のある島×ターン, 国の倉庫に 1・3・6 か月分以上ある島×ターン]
seats: "体制|区切り|power か other" → [技術者の要る施設×ターン, 要る技術者の和, いる技術者の和, 空きのある施設×ターン]
"""

from __future__ import annotations

import hakoniwa_core.modules.market as market_mod
from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.economy import power_fuel
from hakoniwa_core.trade import traders as T

BLOCK = 50
FUELS = ("coal", "fuel")


def group_of(island):
    if T.is_planned(island):
        return "planned"
    return island.regime.get("economy", "-")


def install(out, box):
    piles, restock = out.setdefault("piles", {}), out.setdefault("restock", {})
    state, seats = out.setdefault("state", {}), out.setdefault("seats", {})
    market = market_mod.Market
    original = market._fuel_reserves_after_clearing

    def watched(self, island, ctx, books_by_good, results, rates, official, persons):
        original(self, island, ctx, books_by_good, results, rates, official, persons)
        defs, block = ctx.defs, (ctx.turn - 1) // BLOCK * BLOCK + 1
        head = f"{group_of(island)}|{block}"
        made = {g for f in island.facilities if f.built for g in fac.recipe_of(defs, f)["outputs"]}
        use_of = dict.fromkeys(FUELS, 0)
        for f in island.facilities:
            if not f.built:
                continue
            wanted = f.economy.get("engineers_wanted", 0)
            if wanted > 0:
                kind = "power" if defs.facilities[f.kind].get("category") == "power" else "other"
                have = min(wanted, f.economy.get("engineers", 0))
                row = seats.setdefault(f"{head}|{kind}", [0] * 4)
                for k, v in enumerate((1, wanted, have, have < wanted)):
                    row[k] += v
            if not power_fuel.is_thermal(defs, f) or market_mod.is_stopped(f):
                continue
            expected = self._input_plan(ctx, f, ahead=True)
            if expected <= 0:
                continue
            for good in sorted(power_fuel.fuel_goods(defs, f)):
                use = fac.scale(fac.recipe_of(defs, f)["inputs"][good], expected)
                if use <= 0:
                    continue
                use_of[good] += use
                months = stock.total(f.stock, good) / use
                key = f"{head}|{good}|{'made' if good in made else 'none'}"
                row = piles.setdefault(key, [0, 0.0, 0, 0, 0, 0])
                row[0] += 1
                row[1] = round(row[1] + min(months, 6.0), 3)
                for k, line in enumerate((0.5, 0.99, 1.05, 2.0)):
                    row[k + 2] += months < line
                goal = ctx.config.get("power.fuel_stock_turns")
                why = f.economy.get("fuel_restock_short", {}).get(good)
                if months >= goal - 0.01:
                    why = "full"
                elif power_fuel.acquired(f, good, ctx.turn) >= use:
                    why = "filled"
                spot = f"{key}|{why or 'part'}"
                restock[spot] = restock.get(spot, 0) + 1
        for good, use in use_of.items():
            if use > 0:
                have = stock.total(island.warehouse, good)
                row = state.setdefault(f"{head}|{good}", [0] * 4)
                for k, v in enumerate((1, have >= use, have >= use * 3, have >= use * 6)):
                    row[k] += v

    market._fuel_reserves_after_clearing = watched
