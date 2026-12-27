"""商社の仕入れ（W-364）・工事の材料（W-420）・国の工事の買い値（W-403）・足りない食料の値段（W-362）の直しを
入にしてよいかを、1 回で判定する回しの台本（w364-judge-1228）。腕は 6 つ（--arm）。どれも main の既定の上で、
既定が切の切り替えだけを替える。

- off: 切（比べる元）
- all: 商社の仕入れの直しの組（FX-111 の 6 版・BK-59・W-308 の 4 版）＋ 発電所の直しの組（GT-51・MK-57 の 3 版・FM-95）。
  **W-364 の線 5 本**。停電（W-254）は、記録の回しの見積もりで線に届かないと分かっているので、この回しでは判定しない
  （数は参考の欄に出す。半分以下になっても合格とは言わない）
- works: 国の工事の備えの直し（MK-64、market.works_keep_needed）だけ。**W-420 の線**
- slide: 国の工事の資材の積算を毎月の相場に合わせる直し（MK-65、market.works_price_slide）だけ。**W-403 の線**
- food: 足りない食料を商社の下限や期限の荷の投げ売りの値段にしない直し（MK-59、market.food_ask_by_demand）だけ。
  **W-362 の線**
- every: all ＋ works ＋ slide ＋ food（みな入）。**4 つを一緒に入にしてよいかの線**（害がない事の 3 本）

書く物: w364_dig.py の {name}.dig.json（前の測りと同じ欄）と、{name}.why.json（w364-form5・form6 の回しと
同じ欄と、下の works・site_bids、foodwatch.py の food・waste・hungry・sites）。

works: "体制|50 ターンの区切り" → {islands: 島×ターン, to_state.財: 国の倉庫から国営の施設へ渡った量, held.財:
国の倉庫の量, stopped.財: その財が足りなくて止まった国営の施設×ターン, stopped.any: 何かの原料が足りなくて
止まった国営の施設×ターン, sites: 国の工事の現場×ターン, sites_wait: うち資材を待っている物}

site_bids: "体制|50 ターンの区切り" → {orders: 国庫が払う工事の資材の買い（島×ターン×財）, full: 全部買えた,
part: 一部買えた, missed: 売りがあるのに買い値が届かず 1 つも買えなかった, missed_ref: うち積算し直した値段で
待っていた物, long_missed: 同じ島と財で続けて 4 ターン以上届かなかったときの、4 ターン目から後のターン,
price_wait: 値段で待っている国の工事の現場×ターン, want.財・got.財: 買いを出した量と買えた量}

    python w364_judge.py --scenario plan --seed 1 --turns 500 --name w364j-all-plan-s1 --arm all
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import hakoniwa_core.modules.banking as banking_mod
import hakoniwa_core.modules.market as market_mod
import hakoniwa_core.modules.trade as trade_mod
from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, simulate, stock
from hakoniwa_core.economy import banks, facility_entity
from hakoniwa_core.economy.prices import SITE_USUAL
from hakoniwa_core.trade import traders
from hakoniwa_core.turn.engine import Engine
from hakoniwa_core.units import from_milli

import foodwatch
import planwatch
import stockwhy
import w364_dig as dig

STEADY = "trade.steady_import"
CAP_REVIEW = "autoplan.power_cap_review"
EXPAND = "trade.trader_expand"
ROLL = "loans.trade_rollover"
STAFF = "power.staffing.enabled"
WORKS = "market.works_keep_needed"
SLIDE = "market.works_price_slide"
SLIDE_VALUE = 0.01
FOOD = "market.food_ask_by_demand"
KEEP_CUT = "trade.steady_keep_cut"
HOME_COVER = "trade.steady_home_cover"
ONLY_GOODS = "trade.steady_goods"
IMPORTED_COAL = "firms.entry_counts_imports"
# 腕で替える切り替えの、土台の値（どれも今のままの計算）
TRIAL: dict[str, Any] = {
    EXPAND: False,
    ROLL: False,
    STAFF: False,
    KEEP_CUT: False,
    HOME_COVER: 0.0,
    ONLY_GOODS: [],
    IMPORTED_COAL: False,
    WORKS: False,
    SLIDE: 0,
    FOOD: False,
}
POWER_SET: dict[str, Any] = {CAP_REVIEW: True, STAFF: True, IMPORTED_COAL: True}
IMPORT_SET: dict[str, Any] = {
    STEADY: True,
    KEEP_CUT: True,
    HOME_COVER: 1.0,
    EXPAND: True,
    ROLL: True,
}
ARMS: dict[str, dict[str, Any]] = {
    "off": {},
    "all": IMPORT_SET | POWER_SET,
    "works": {WORKS: True},
    "slide": {SLIDE: SLIDE_VALUE},
    "food": {FOOD: True},
}
ARMS["every"] = ARMS["all"] | ARMS["works"] | ARMS["slide"] | ARMS["food"]
WORKS_GOODS = ("fuel", "electronics")


def watch_works(out: dict[str, Any]) -> None:
    """国の倉庫から国営の施設へ渡った量と、止まった国営の施設・資材を待つ現場を数える（読むだけ）。"""
    table = out.setdefault("works", {})
    run_turn = Engine.run_turn

    def watched(self, world, *args, **kwargs):
        result = run_turn(self, world, *args, **kwargs)
        block = (world.turn - 1) // dig.BLOCK * dig.BLOCK + 1
        for island in world.islands.values():
            if not island.has_economy:
                continue
            row = table.setdefault(f"{dig.group_of(island)}|{block}", {})
            dig._add(row, "islands", 1)
            for good in WORKS_GOODS:
                key = f"warehouse.to_state.{good}"
                dig._add(row, f"to_state.{good}", float(island.stats.get(key, 0)))
                held = float(from_milli(stock.total(island.warehouse, good)))
                dig._add(row, f"held.{good}", held)
            for f in island.facilities:
                if f.owner != "state":
                    continue
                if not f.built:
                    dig._add(row, "sites", 1)
                    dig._add(row, "sites_wait", int(bool(f.ext.get("no_materials_turns"))))
                elif f.status.startswith(("input:", "input_price:")):
                    dig._add(row, "stopped.any", 1)
                    good = f.status.split(":")[1]
                    if good in WORKS_GOODS:
                        dig._add(row, f"stopped.{good}", 1)
        return result

    Engine.run_turn = watched


def watch_site_bids(out: dict[str, Any]) -> None:
    """国庫が払う工事の資材の買いが、売りがあるのに値段で買えなかった数を数える（読むだけ。W-403）。"""
    table = out.setdefault("site_bids", {})
    streak: dict[
        tuple[int, str], tuple[int, int]
    ] = {}  # (島, 財) → (最後に届かなかったターン, 続き)
    adapt = market_mod.Market._adapt_materials

    def adapted(island, ctx, books_by_good, results=None):
        known = island.economy.ext.get(SITE_USUAL, {})
        refs = {good: entry.get("ref", 0) for good, entry in known.items()}
        block = (ctx.turn - 1) // dig.BLOCK * dig.BLOCK + 1
        row = table.setdefault(f"{dig.group_of(island)}|{block}", {})
        for good, book in books_by_good.items():
            result = (results or {}).get(good)
            if result is None:
                continue
            want = got = limit = 0
            for (order, party), bought in zip(book.buys, result.bought, strict=False):
                if (
                    party.kind in market_mod.MATERIAL_BUYERS
                    and party.payer.entity == ledger.GOV
                    and order.limit is not None
                ):
                    want += order.quantity
                    got += bought
                    limit = max(limit, order.limit)
            if want <= 0:
                continue
            dig._add(row, "orders", 1)
            dig._add(row, f"want.{good}", float(from_milli(want)))
            dig._add(row, f"got.{good}", float(from_milli(got)))
            offers = [
                (order.limit, sold < order.quantity)
                for (order, party), sold in zip(book.sells, result.sold, strict=False)
                if order.limit is not None and not party.clearance and not party.expiring
            ]
            left = [ask for ask, unsold in offers if unsold]
            ask = min(left) if left else (result.price if result.volume > 0 and offers else 0)
            if got >= want:
                dig._add(row, "full", 1)
            elif got > 0:
                dig._add(row, "part", 1)
            elif ask > limit:
                dig._add(row, "missed", 1)
                dig._add(row, "missed_ref", int(0 < refs.get(good, 0) <= limit))
                last, run = streak.get((island.id, good), (0, 0))
                run = run + 1 if last == ctx.turn - 1 else 1
                streak[(island.id, good)] = (ctx.turn, run)
                dig._add(row, "long_missed", int(run >= 4))
        adapt(island, ctx, books_by_good, results)
        waiting = sum(
            bool(f.ext.get("material_price_wait"))
            for f in island.facilities
            if f.owner == "state" and not f.built
        )
        dig._add(row, "price_wait", waiting)

    market_mod.Market._adapt_materials = staticmethod(adapted)


def watch_loans(out: dict[str, Any]) -> None:
    """銀行の返済の段の前後で、商社の運転資金の動きを数える（読むだけ）。"""
    table = out.setdefault("loans", {})
    stage = banking_mod.Banking
    service = stage._service_loans

    def serviced(self, island, ctx, lent):
        rows = {}
        for f in traders.traders_of(island, ctx.config):
            name = facility_entity(f.id)
            loans = banks.loans_by_borrower(island, name)
            due = working = works = 0
            for x in loans:
                left = banks.outstanding(island, x)
                if x.purpose == banks.WORKING:
                    working += left
                    due += min(left, x.installment) if ctx.turn >= x.repay_from else 0
                elif x.purpose == banks.CONSTRUCTION:
                    works += left
            worth = sum(traders.trade_collateral(island, f))
            rows[f.id] = [1, working, works, worth, 0, due, 0]
        lend = banks.lend

        def lending(island_, bank, borrower, amount, purpose, *args, **kwargs):
            if purpose == banks.WORKING and borrower.startswith("fac:"):
                row = rows.get(int(borrower.split(":")[1]))
                if row is not None:
                    row[4] += amount
            return lend(island_, bank, borrower, amount, purpose, *args, **kwargs)

        banks.lend = lending
        try:
            service(self, island, ctx, lent)
        finally:
            banks.lend = lend
        block = (ctx.turn - 1) // dig.BLOCK * dig.BLOCK + 1
        for f in traders.traders_of(island, ctx.config):
            row = rows.get(f.id)
            if row is None:
                continue
            loans = banks.loans_by_borrower(island, facility_entity(f.id))
            row[6] = int(any(x.arrears for x in loans))
            key = f"{dig.group_of(island)}|{block}|{min(2, fac.size_of(f))}"
            total = table.setdefault(key, [0] * 7)
            for i, v in enumerate(row):
                total[i] += v

    stage._service_loans = serviced


def main(argv: list[str]) -> int:
    name, _ = dig.take(argv, "--name")
    arm, _ = dig.take(argv, "--arm")
    # 手元の試しの切り替え（名前=値,名前=値）。測りでは使わない
    extra, argv = dig.take(argv, "--set")
    if not name or arm not in ARMS:
        raise SystemExit(f"--name と --arm {'|'.join(ARMS)} が要る")
    want = dict(ARMS[arm])
    for part in filter(None, (extra or "").split(",")):
        k, v = part.split("=")
        want[k] = json.loads(v)
    out: dict[str, Any] = {"arm": arm, "trial": {}, "load": {}, "goods": {}, "sizes": {}}
    box: dict[str, Any] = {}
    stockwhy.install(out, box)
    planwatch.install(out, box)
    foodwatch.install(out, box)
    watch_loans(out)
    watch_works(out)
    watch_site_bids(out)
    dig.ARMS = {arm: (bool(want.get(CAP_REVIEW)), bool(want.get(STEADY)))}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for path_ in sorted((set(TRIAL) | set(want)) - {STEADY, CAP_REVIEW}):
            if path_ in TRIAL and game.config.get(path_) != TRIAL[path_]:
                raise SystemExit(f"土台が違う: {path_} = {game.config.get(path_)!r}")
            if path_ in want:
                dig.set_switch(game.config.raw, path_, want[path_])
            out["trial"][path_] = game.config.get(path_)
        box["config"] = game.config
        box["tradable"] = set(trade_mod.tradable_goods(game.defs))
        return game

    simulate.load_game = load_game
    stage = next(
        c for c in vars(trade_mod).values() if isinstance(c, type) and hasattr(c, "_allocate")
    )
    allocate = stage._allocate

    def allocated(self) -> None:
        allocate(self)
        block = (self.turn - 1) // dig.BLOCK * dig.BLOCK + 1
        for i in self.ids:
            island = self.world.islands[i]
            regime = dig.group_of(island)
            sizes = [fac.size_of(f) for f in traders.traders_of(island, self.config)]
            row = out["sizes"].setdefault(f"{regime}|{block}", [0, 0, 0, 0])
            for k, v in enumerate((1, len(sizes), sum(sizes), sum(x > 1 for x in sizes))):
                row[k] += v
            for f in traders.traders_of(island, self.config, self.turn):
                cap = traders.capacity(self.config, f)
                held = moved = 0
                short = money = 0
                got_of = {}  # 財 → 圏ごとの割り振りの合計（量・わけ）
                for (m_, fid, good, _), a in self.alloc.items():
                    if m_ == i and fid == f.id:
                        q, w = got_of.get(good, (0, None))
                        got_of[good] = (q + a.qty, a.why or w)
                for good, item in traders.goods_of(f).items():
                    key = f"{regime}|{block}|{good}"
                    if item.get("dir") == traders.EXPORT:
                        weight = trade_mod.weight(self.defs, good, stock.total(f.stock, good))
                        held += weight
                        if weight:
                            out["goods"].setdefault(key, [0] * 8)[7] += weight // 1000
                    if good not in got_of:
                        continue
                    qty, why = got_of[good]
                    unit = traders.unit_weight(self.defs, good)
                    weight = qty * unit // traders.QUANTITY_SCALE
                    moved += weight
                    row = out["goods"].setdefault(key, [0] * 8)
                    row[0] += 1
                    if why == trade_mod.WHY_CAPACITY:
                        short += 1
                        row[1] += 1
                        row[2] += qty <= 0
                    elif why == trade_mod.WHY_MONEY:
                        money += 1
                        row[3] += 1
                        row[4] += qty <= 0
                    row[5] += weight // 1000
                    row[6] += traders.is_steady(item)
                row = out["load"].setdefault(f"{regime}|{block}", [0] * 7)
                for k, v in enumerate(
                    (1, cap // 1000, held // 1000, moved // 1000, short > 0, held >= cap, money > 0)
                ):
                    row[k] += v

    stage._allocate = allocated
    code = dig.main(argv)
    planwatch.finish(out)
    path = f"{name}.why.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    return code if os.path.exists(path) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
