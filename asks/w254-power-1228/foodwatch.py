"""足りない食料の値下がりと捨てた食料（W-362）、商社の建て増しの工事（W-308）、工事の資材の値段
（W-403）を数える（読むだけ。計算は変えない）。

food: "体制|50 ターンの区切り|財|一番の売り手|様子" → [島×ターン, うち値段が 1 ターンに 5% 以上下がった,
  うち上がった, うち商社も売っていて、そのターンの値段では輸入が引き合わない]（市場経済と混合経済の島）。
  様子は、欲しい量 W ÷ 今の値段以下の売り S が 1.1 以上で short・0.9 以下で glut・その間は even。W は今の
  値段以上の指値の買い（国の備蓄の買い足しを除く）＋ 飢えていない家計が、売りの取り分で止まって頼まなかった量。
  一番の売り手は、今の値段以下で出た売りの量が一番多い組（market の BUYER_GROUPS の名前）
waste: "体制|区切り|財|持ち主" → [傷んで捨てた量, 島の市場で売れた量]（持ち主は trader 商社・maker 作り手・
  store 国の倉庫。値段を問わない売りも、値引きの売りも、売れた量に入る）
hungry: "体制|区切り" → [島×ターン, うち食べられた割合が 95% に届かない]
sites: "体制|区切り" → [島×ターン, 工事中の商社, うち 12 ターン以上進んでいない, やめた商社の工事]
materials: "体制|区切り|財" → [島×ターン, log(値段 ÷ 初めの値段) の和]（工事の資材 5 つ）
"""

from __future__ import annotations

import math
from collections import Counter

import hakoniwa_core.modules.market as mk
from hakoniwa_core import gate, stock, trade
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.trade import traders as T

BLOCK = 50
SHORT, GLUT, FALL = 1.1, 0.9, 0.95
HUNGRY = 0.95
LONG = 12
MATERIALS = ("wood", "stone", "building_materials", "steel", "machinery")
OWNERS = {
    mk.GROUP_TRADER: "trader",
    mk.GROUP_PRIVATE: "maker",
    mk.GROUP_STATE: "maker",
    mk.GROUP_WAREHOUSE: "store",
    mk.GROUP_CONTRACT: "store",
}


def install(out, box):
    food, waste = out.setdefault("food", {}), out.setdefault("waste", {})
    hungry, sites = out.setdefault("hungry", {}), out.setdefault("sites", {})
    materials = out.setdefault("materials", {})
    start: dict[str, int] = {}
    foods: set[str] = set()
    more: dict[int, dict[str, int]] = {}  # 島 → 財 → 取り分で止まって頼まなかった量（このターン）
    seen: dict[int, dict[str, tuple]] = {}  # 島 → 財 → (W, 組ごとの S, 前の値段)（このターン）
    lost: dict[int, Counter] = {}  # 島 → (財, 持ち主) → 捨てた量（このターン）

    def add(table, key, values):
        row = table.setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def goods(defs):
        if not foods:
            foods.update(g for g, d in defs.goods.items() if "food" in d)
        return foods

    unplaced0 = mk.Market._food_unplaced

    def unplaced(island, menu, held_back, ordered, left):
        more[island.id] = dict(held_back)
        return unplaced0(island, menu, held_back, ordered, left)

    asks0 = mk.Market._landed_asks

    def landed_asks(island, ctx, good, book, low, high):
        asks = asks0(island, ctx, good, book, low, high)
        if good in goods(ctx.defs) and not mk.planning.is_planned(island, ctx.defs):
            ref = island.economy.prices.get(good, 1)
            want = more.get(island.id, {}).get(good, 0) + sum(
                o.quantity
                for o, p in book.buys
                if not p.stockpile and mk.auction.buy_limit(o, high) >= ref
            )
            by: Counter = Counter()
            for o, p in book.sells:
                if o.quantity > 0 and mk.auction.sell_limit(o) <= ref:
                    by[mk.party_group(ctx.config, p)] += o.quantity
            seen.setdefault(island.id, {})[good] = (want, by, ref)
        return asks

    spoil0 = mk.Market._spoil

    def spoil(island, ctx):
        def held():
            c: Counter = Counter()
            for f in island.facilities:
                who = "trader" if trade.is_trader(ctx.config, f) else "maker"
                for g in goods(ctx.defs):
                    c[(g, who)] += stock.total(f.stock, g)
            for g in foods:
                c[(g, "store")] += stock.total(island.warehouse, g)
            return c

        before = held()
        result = spoil0(island, ctx)
        lost[island.id] = before - held()
        return result

    mk.Market._landed_asks = staticmethod(landed_asks)
    mk.Market._food_unplaced = staticmethod(unplaced)
    mk.Market._spoil = staticmethod(spoil)
    watch0 = gate.Recorder._watch

    def watch(self, island, turn, rec, w):
        watch0(self, island, turn, rec, w)
        config, defs = box["config"], self.defs
        planned = T.is_planned(island)
        regime = "planned" if planned else island.regime.get("economy")
        key = f"{regime}|{(turn - 1) // BLOCK * BLOCK + 1}"
        ratio = island.stats.get("food.ratio")
        add(hungry, key, [1, int(ratio is not None and ratio < HUNGRY)])
        for (good, who), qty in lost.pop(island.id, {}).items():
            add(waste, f"{key}|{good}|{who}", [qty, 0])
        for m in island.markets:
            if m.good in goods(defs):
                for group, (_, sold) in (m.sellers or {}).items():
                    if sold and group in OWNERS:
                        add(waste, f"{key}|{m.good}|{OWNERS[group]}", [0, sold])
        found = None
        for good, (want, by, ref) in seen.pop(island.id, {}).items():
            total = sum(by.values())
            if total <= 0:
                continue
            r = want / total
            state = "short" if r >= SHORT else "glut" if r <= GLUT else "even"
            price = island.economy.prices.get(good, 1)
            unpaid = 0
            if state == "short" and by.get(mk.GROUP_TRADER):
                if found is None:
                    found = T.prospects(island, defs, config)
                unpaid = int(not T.importable(found.get(good)))
            lead = max(by, key=by.get)
            row = [1, int(price <= ref * FALL), int(price > ref), unpaid]
            add(food, f"{key}|{good}|{lead}|{state}", row)
        if not start:
            start.update(initial_prices(defs, config))
        for good in MATERIALS:
            price = island.economy.prices.get(good, 0)
            if price > 0 and start.get(good):
                add(materials, f"{key}|{good}", [1, math.log(price / start[good])])
        works = [f for f in island.facilities if not f.built and trade.is_trader(config, f)]
        long = sum(f.ext.get("stalled_turns", 0) >= LONG for f in works)
        kind = config.get("trade.trader_facility")
        dropped = sum(
            e.kind == "private_site_abandoned" and (e.args or {}).get("facility") == kind
            for e in island.log
        )
        add(sites, key, [1, len(works), long, dropped])

    gate.Recorder._watch = watch
