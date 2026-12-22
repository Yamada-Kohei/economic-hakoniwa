"""商社の荷を買った値段で数えた GDP（FX-106）がマイナスになる月のわけを見る、記録だけの部品。計算は変えない。

w330-ship-cap2-1222 の台本 ship_cap_probe.py（一字も変えていない）で同じ世界を回し直し、商社の荷が手元から
なくなった道すじを、商社×品ごとに分けて数える:

- 売り損（島）・売り損（圏）: 仕入れ値より安く売った（売り上げとの差だけを数える）
- 廃棄: 36 ターン売れずに捨てた（trade.dispose_write_off）
- 沈没・取り立て: 沈んだ荷、占領軍や反乱軍に取り立てられた荷
- 傷み: 持ち越せる期間を過ぎて捨てた

書く物:
- <名前>.loss.json: 25 ターン目からの全部の島×ターンの数え。道すじごとの、GDP の 5・10・30・50・100% 以上だった
  島×ターンと仕入れ値の合計、数え方ごとの GDP のマイナスと落ち込み（前の 6 か月の中央値の 1/1.5・1/2 より下）、
  大きかった順の 60 件
- <名前>.rows.jsonl: --watch の島の、前 40 ターンから後 2 ターンまで。商社の品ごとの荷の動きと、商社の様子

数え方は 4 通り: price = 島の値段、cost = 買った値段（今の FX-106）、scrap = 買った値段から廃棄の分を引かない形、
once = 廃棄に加えて沈没・取り立ての分も引かない形。

    python cargo_loss_dig.py --watch 19:340 --arm capgdp --scenario open --seed 1 --turns 342 --name neg-capgdp-open-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ship_cap_probe
from cargo_record import BEFORE, WARMUP, CargoRecord, add, books_by_good, island_prices

from hakoniwa_core import stock
from hakoniwa_core.economy import books, facility_entity
from hakoniwa_core.modules import accounts as acc
from hakoniwa_core.modules import market as mk
from hakoniwa_core.trade import is_trader, traders
from hakoniwa_core.units import money_of

SCRAPPED, LOST, SPOILED = "廃棄", "沈没・取り立て", "傷み"
SOLD_HOME, SOLD_BLOC = "売り損（島）", "売り損（圏）"
SHARES = (5, 10, 30, 50, 100)
DROPS = (1.5, 2.0)
VIEWS = ("price", "cost", "scrap", "once")
TOP = 60
STATE = ("dir", "x", "m", "age", "transit", "hold", "outlet", "reexport", "reexport_age", "dispose_ref", "nb", "why")


class LossRecord:
    def __init__(self, watch: list[tuple[int, int]]) -> None:
        self.watch = watch
        self.where: dict[int, tuple[int, int]] = {}  # id(施設) → (島, 施設)
        self.item: dict[int, tuple[int, int, str]] = {}  # id(品の記録) → (島, 施設, 品)
        self.last: tuple[tuple[int, int, str], int, int] | None = None  # 直前に外した (どの荷, 量, 仕入れ値)
        # (島, 施設, 品) → 道すじ → [量, 仕入れ値, 売り上げ]
        self.went: dict[tuple[int, int, str], dict[str, list[int]]] = {}
        self.opening: dict[int, dict[int, dict[str, int]]] = {}
        self.seen: dict[int, dict[str, Any]] = {}
        self.past: dict[int, dict[str, list[float]]] = {}
        self.rows: list[dict[str, Any]] = []
        self.top: list[dict[str, Any]] = []
        self.out: dict[str, Any] = {
            "island_turns": 0,
            "share": {},  # "道すじ|%" → なくなった仕入れ値（売り損は差額）が GDP の普段の額のその % 以上の島×ターン
            "sum": {},  # 道すじ → 合計（物価指数 100 に直した額）
            "gdp": 0.0,  # 同じ直し方の GDP（島の値段）の合計
            "negative": {},  # 数え方 → マイナスの島×ターン
            "drops": {},  # "数え方|倍" → 前の 6 か月の中央値をその倍で割った額を下回った島×ターン
        }

    # --- 段と関数を包む（読むだけ） ------------------------------------------------------------------

    def install(self) -> None:
        take, forget, scrap, gap, entry = (
            traders.take_cost, traders._forget_lost, traders._write_off, traders.cover_price_gap, traders.entry
        )
        spoil = mk.Market._spoil
        market, close = mk.Market.run_island, acc.Accounts.run_island
        inside: list[str] = []

        def counted_entry(f: Any, good: str) -> Any:
            item = entry(f, good)
            place = self.where.get(id(f))
            if place is not None:
                self.item[id(item)] = (*place, good)
            return item

        def counted_take(item: Any, qty: int) -> int:
            cost = take(item, qty)
            who = self.item.get(id(item))
            self.last = (who, qty, cost) if who else None
            if who and inside:
                self._gone(who, inside[-1], qty, cost, 0)
            return cost

        def counted_forget(f: Any) -> None:
            inside.append(LOST)
            try:
                forget(f)
            finally:
                inside.pop()

        def counted_spoil(island: Any, ctx: Any) -> None:
            inside.append(SPOILED)
            try:
                spoil(island, ctx)
            finally:
                inside.pop()

        def counted_scrap(island: Any, config: Any, f: Any, good: str, item: Any) -> bool:
            qty, cost = item["held"]
            done = scrap(island, config, f, good, item)
            if done:
                self._gone((island.id, f.id, good), SCRAPPED, qty, cost, 0)
            return done

        def counted_gap(island: Any, f: Any, entity: str, cost: int, received: int) -> None:
            if self.last is not None and self.last[2] == cost:
                who, qty, _ = self.last
                self._gone(who, SOLD_BLOC if self.trading else SOLD_HOME, qty, cost, received)
            self.last = None
            gap(island, f, entity, cost, received)

        def market_stage(stage: Any, island: Any, ctx: Any) -> Any:
            self.trading = False
            done = market(stage, island, ctx)
            self.trading = True
            return done

        def accounts_stage(stage: Any, island: Any, ctx: Any) -> Any:
            if island.has_economy:
                self._close(island, ctx)
            return close(stage, island, ctx)

        self.trading = False
        traders.take_cost, traders._forget_lost, traders._write_off = counted_take, counted_forget, counted_scrap
        traders.cover_price_gap, traders.entry = counted_gap, counted_entry
        mk.Market._spoil = staticmethod(counted_spoil)
        # 市場の段の初めの帳簿は、cargo_record.py と同じく、段の関数を包む外側で覚える
        inner = market_stage

        def opening_stage(stage: Any, island: Any, ctx: Any) -> Any:
            self._open(island, ctx.config)
            return inner(stage, island, ctx)

        mk.Market.run_island, acc.Accounts.run_island = opening_stage, accounts_stage

    def _gone(self, who: Any, why: str, qty: int, cost: int, received: int) -> None:
        if qty > 0 or cost > 0:
            seen = self.went.setdefault(who, {}).setdefault(why, [0, 0, 0])
            for k, v in enumerate((qty, cost, received)):
                seen[k] += v

    def _note(self, island: Any, config: Any) -> None:
        for f in island.facilities:
            if is_trader(config, f):
                self.where[id(f)] = (island.id, f.id)
                for good, item in f.economy.get("trade", {}).get("goods", {}).items():
                    self.item[id(item)] = (island.id, f.id, good)

    def _open(self, island: Any, config: Any) -> None:
        self._note(island, config)
        for who in [w for w in self.went if w[0] == island.id]:  # 前の月の決算の後の分は、今月の GDP に入らない
            del self.went[who]
        self.opening[island.id] = {f.id: books_by_good(f) for f in island.facilities if is_trader(config, f)}

    def _close(self, island: Any, ctx: Any) -> None:
        """決算の段の初め: 商社の荷の増減を、島の値段と買った値段で数える。"""
        prices, flows = island_prices(island, ctx.defs, ctx.config), books.stock_flows(island)
        total, goods = 0, []
        watched = any(i == island.id and t - 40 <= ctx.turn <= t + 2 for i, t in self.watch)
        for f in island.facilities:
            if not is_trader(ctx.config, f):
                continue
            before, now, moved = self.opening.get(island.id, {}).get(f.id, {}), books_by_good(f), flows.get(f.id, {})
            records = f.economy.get("trade", {}).get("goods", {})
            for good in sorted({*before, *now, *moved}):
                change = now.get(good, 0) - before.get(good, 0)
                diff = money_of(prices.get(good, 0), moved.get(good, 0)) - change
                total += diff
                if watched:
                    item = records.get(good, {})
                    goods.append(
                        {
                            "trader": f.id, "good": good, "price": prices.get(good, 0), "moved": moved.get(good, 0),
                            "book": [before.get(good, 0), now.get(good, 0)], "diff": diff,
                            "left": stock.total(f.stock, good), "went": self.went.get((island.id, f.id, good), {}),
                            "sold_home": sum(
                                r.amount for r in island.trades if r.good == good and r.seller == facility_entity(f.id)
                            ),
                            "state": {k: item[k] for k in STATE if k in item},
                        }
                    )
        lost: dict[str, int] = {}
        for (i, trader, good), ways in self.went.items():
            if i != island.id:
                continue
            for why, (qty, cost, received) in ways.items():
                amount = max(0, cost - received)
                if amount:
                    lost[why] = lost.get(why, 0) + amount
                    self.top.append(
                        {
                            "turn": ctx.turn, "island": i, "trader": trader, "good": good, "why": why, "qty": qty,
                            "book": cost, "received": received, "amount": amount, "unit_price": prices.get(good, 0),
                        }
                    )
        self.seen[island.id] = {"diff": total, "lost": lost, "goods": goods, "watched": watched}

    # --- 1 ターンの終わりに数える -------------------------------------------------------------------

    def turn(self, world: Any, config: Any) -> None:
        at_cost, t, normal = bool(config.get("trade.cargo_at_cost.gdp")), world.turn, {}
        for island in world.islands.values():
            seen = self.seen.pop(island.id, None)
            if not island.has_economy or seen is None:
                continue
            s, lost = island.stats, seen["lost"]
            gdp = float(s.get("gdp", 0) or 0)
            price, cost = (gdp + seen["diff"], gdp) if at_cost else (gdp, gdp - seen["diff"])
            scrap = cost + lost.get(SCRAPPED, 0)
            views = {"price": price, "cost": cost, "scrap": scrap, "once": scrap + lost.get(LOST, 0)}
            past = self.past.setdefault(island.id, {v: [] for v in VIEWS})
            base = statistics.median(past["cost"]) if past["cost"] else 0.0
            normal[island.id] = (base, views)
            if t > WARMUP and len(past["cost"]) == BEFORE and base > 0:
                self._count(s, lost, views, past, base)
            for view, value in views.items():
                past[view] = [*past[view], value][-BEFORE:]
            if seen["watched"]:
                self.rows.append(
                    {
                        "turn": t, "island": island.id, "economy": island.regime.get("economy"), **views,
                        "lost": lost, "gdp": {k: v for k, v in s.items() if k.startswith("gdp")},
                        "cpi": s.get("cpi"), "unemployment": s.get("unemployment"), "goods": seen["goods"],
                        "log": [[e.kind, e.args] for e in island.log if e.kind.startswith("trader_")][:20],
                    }
                )
        kept = [e for e in self.top if "share" in e]
        for e in self.top:
            if "share" not in e and t > WARMUP and normal.get(e["island"], (0, None))[0] > 0:
                base, views = normal[e["island"]]
                e.update(share=round(e["amount"] / base, 4), normal=round(base), **{k: round(v) for k, v in views.items()})
                kept.append(e)
        self.top = sorted(kept, key=lambda e: -e["share"])[:TOP]
        self.went.clear(), self.where.clear(), self.item.clear()

    def _count(self, s: Any, lost: dict[str, int], views: Any, past: Any, base: float) -> None:
        out, cpi = self.out, float(s.get("cpi", 0) or 0)
        real = 100.0 / cpi if cpi else 0.0
        out["island_turns"] += 1
        out["gdp"] += views["price"] * real
        for why, amount in lost.items():
            add(out["sum"], why, amount * real)
            for share in SHARES:
                if amount * 100 >= share * base:
                    add(out["share"], f"{why}|{share}")
        for view, value in views.items():
            if value < 0:
                add(out["negative"], view)
            middle = statistics.median(past[view])
            for line in DROPS:
                if middle > 0 and value < middle / line:
                    add(out["drops"], f"{view}|{line}")

    def save(self, name: str) -> None:
        with open(f"{name}.loss.json", "w", encoding="utf-8") as fh:
            json.dump({**self.out, "top": self.top}, fh, ensure_ascii=False)
        with open(f"{name}.rows.jsonl", "w", encoding="utf-8") as fh:
            for row in self.rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def main(argv: list[str]) -> int:
    at = argv.index("--watch")
    watch = [(int(i), int(t)) for i, t in (w.split(":") for w in argv[at + 1].split(","))]
    rest = argv[:at] + argv[at + 2 :]
    name = rest[rest.index("--name") + 1]
    record = LossRecord(watch)
    install, turn = CargoRecord.install, CargoRecord.turn

    def installed(self: CargoRecord) -> None:
        install(self)
        record.install()

    def counted(self: CargoRecord, world: Any, config: Any, defs: Any) -> None:
        turn(self, world, config, defs)
        record.turn(world, config)

    CargoRecord.install, CargoRecord.turn = installed, counted
    code = ship_cap_probe.main(rest)
    record.save(name)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
