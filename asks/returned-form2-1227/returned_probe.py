"""貿易の段の小さな直し 2 つを測る台本（包み returned-form2-1227）。

腕（--arm）:

- off: 2 つとも切
- unmet: trade.unmet_without_stockpile（FX-113、台帳 W-378）だけ入。計画経済の商社の輸入の決めと国の返事が、島で買えなかった量を、
  国の備えの買い足しを除いて数える
- both: 2 つとも入。足すのは trade.returned_cargo_keeps（FX-20、台帳 W-381）: 圏で売れ残って島に戻した輸出の荷を、輸入の荷と同じ
  形で売る（指値は仕入れ値と今の島の値段の安い方、売れ残りはアウトレットへ。計画経済の島は、傷む分だけを「今夜捨てられる分」とみる）

ほかの設定はどの腕も同じで、版の既定のまま。数える物は clgr-flow-1223 の台本（shared_probe.py・line_part.py）のままで、
{name}.probe.json に次の欄を足す（読むだけで、計算は変えない）:

- hidden: "財|period" → [隠れた島×ターン, うち不足が 0 に見えていた数, 隠れた量, 本当に買えなかった量]（計画経済の島。隠れた =
  備えの買いを引かないと不足が小さく見える。どの腕も同じ物差しで数える）
- planned: "財|period" → [買いたかった量, 本当に買えなかった量, 商社の輸入の荷の売れた量]（計画経済の島。穀物・石炭・鉄鉱石・
  石油燃料・化学品）
- price: "体制|period" → [島×財×ターン, 値段が値幅の下端まで下がった数, 上がった数, （後の値段 ÷ 前の値段）の和 × 1000]。島に
  戻した荷が売りに出ていた島×財×ターンだけ（計画経済の島は公定価格なので数えない）。下端まで = 前の値段の 0.905 倍以下
- price_goods: 財 → 同じ 4 つ
- returned: "財|ふだん か 値下げ" → [注文の数, 出した量, 売れた量]（島に戻した荷。値下げ = アウトレット。同じ荷を両方に出すので、
  出した量は重なる）
- returned_by: "体制|period|ふだん か 値下げ" → 同じ 3 つ
- cancelled: "傷む か 傷まない" → [いったん約定した量, 残った約定の量, 取り消された注文の数]（ふだんの売りだけ。傷む = 今夜捨て
  られる分のある荷で、持ち越せると印を付けていない注文）
- dumped: "体制|輸出 か 輸入" → [廃棄した回数, 量]（長く売れず商社が捨てた荷）
- traders: "体制|period" → [商社×ターン, 倒産, 撤退]
- rivals: "倒産か撤退|作り手・買い手・ほか" → 数（商社のほかの施設。その前の 24 ターンに、作る財が島に戻した荷として売りに出て
  いれば作り手、原料が出ていれば買い手、両方なら作り手に数える）

    python returned_probe.py --arm off|unmet|both --scenario plan --seed 1 --turns 500 --name rf2-both-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.modules import market as market_mod
from hakoniwa_core.trade import traders
from hakoniwa_core.turn import Engine

import line_part as lp
import shared_probe as sp

FIXES = ("trade.unmet_without_stockpile", "trade.returned_cargo_keeps")
BASE = (*sp.SWITCHES, "trade.fresh_bloc_choice", "trade.second_bloc_import")  # どの腕でも入の物
ARMS = {"off": (), "unmet": FIXES[:1], "both": FIXES}
LOW = 0.905  # 値段がこの割合まで下がれば、値幅（market.band = 0.1）の下端まで下がったとみる
SEEN = ("grain", "coal", "iron_ore", "fuel", "chemicals")
TRADING = "trading"
sp.ARMS.clear()
sp.ARMS.update({arm: sp.SWITCHES for arm in ARMS})  # shared_probe の確かめ（段階と季節の流れが定義にあるか）に渡す


def make_game(arm: str, path: str | None) -> Game:
    config = load_config(path or default_config_path())
    for name in BASE:
        if config.get(name) is not True:
            raise SystemExit(f"土台が違う: {name} = {config.get(name)!r}")
    for name in FIXES:
        head, tail = name.split(".")
        if config.raw[head].get(tail) is not False:
            raise SystemExit(f"土台が違う: {name} = {config.raw[head].get(tail)!r}")
        config.raw[head][tail] = name in ARMS[arm]
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(
        config=config,
        defs=defs,
        registry=registry,
        engine=Engine(defs, config, registry),
        calendar=world_calendar(config),
    )


class Counts:
    """2 つの直しが働いた所の数え（読むだけ）。"""

    def __init__(self) -> None:
        names = ("hidden", "planned", "price", "price_goods", "returned", "returned_by", "cancelled", "dumped")
        self.out: dict[str, Any] = {k: {} for k in (*names, "traders", "rivals")}
        self.turn = 1
        self.sent: dict[tuple[int, str], int] = {}  # 今の島の (施設, 財) → 戻した荷のうち今夜捨てられる量
        self.before: tuple[int, list[int]] = (0, [])  # (約定の結果の id, 回す前の売りごとの約定の量)
        self.prices: dict[tuple[int, str], int] = {}  # (島, 財) → 戻した荷が売りに出た時の値段（計画経済を除く）
        self.offered: dict[tuple[int, str], int] = {}  # (島, 財) → 戻した荷が売りに出た最後のターン
        self.places: dict[tuple, list[tuple[str, str]]] = {}  # 前のターンの終わりの場所 → [(施設の種類, 作り方)]

    def add(self, table: str, key: str, values: tuple) -> None:
        row = self.out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def install(self) -> None:
        me = self
        home, market, write_off = traders.home_orders, market_mod.Market, traders._write_off
        late, settle, closing = market._late_to_eaters.__func__, market._settle, market._trader_sales

        def home_orders(island, defs, config, turn):
            found = home(island, defs, config, turn)
            me.sent = {}
            planned = traders.is_planned(island)
            for o in found:
                item = traders.goods_of(o.facility).get(o.good) or {}
                if o.side != "sell" or item.get("dir") != traders.EXPORT:
                    continue
                me.sent[o.facility.id, o.good] = stock.expiring(o.facility.stock, o.good, turn, defs.goods)
                me.offered[island.id, o.good] = turn
                if not planned:
                    me.prices[island.id, o.good] = island.economy.prices.get(o.good, 1)
            return found

        def late_to_eaters(cls, book, result):
            me.before = (id(result), list(result.sold))
            return late(cls, book, result)

        def settled(this, island, ctx, good, book, result, *args, **kwargs):
            if me.before[0] == id(result):
                me.cancelled(good, book, me.before[1], result.sold)
            me.before = (0, [])
            return settle(this, island, ctx, good, book, result, *args, **kwargs)

        def trader_sales(island, ctx, books, results):
            for good, book in books.items():
                me.returned(island, good, book, results.get(good))
            return closing(island, ctx, books, results)

        def written_off(island, config, f, good, item):
            total, way = stock.total(f.stock, good), item.get("dir")
            done = write_off(island, config, f, good, item)
            if done:
                word = "輸出" if way == traders.EXPORT else "輸入"
                me.add("dumped", f"{lp.regime_of(island)}|{word}", (1, total))
            return done

        traders.home_orders = home_orders
        traders._write_off = written_off
        market._late_to_eaters = classmethod(late_to_eaters)
        market._settle = settled
        market._trader_sales = staticmethod(trader_sales)

    def mine(self, good: str, party: Any) -> bool:
        """今の島で、商社が島に戻した輸出の荷の売りか。"""
        return party.facility is not None and (party.facility.id, good) in self.sent

    def cancelled(self, good: str, book: Any, first: list[int], kept: list[int]) -> None:
        """ふだんの売りの、いったん約定した量と、ほかの売りに回した後に残った量。"""
        for i, (_, party) in enumerate(book.sells):
            if not self.mine(good, party) or party.clearance:
                continue
            spoils = self.sent[party.facility.id, good] > 0 and not party.keeps
            self.add("cancelled", "傷む" if spoils else "傷まない", (first[i], kept[i], int(first[i] > kept[i])))

    def returned(self, island: Any, good: str, book: Any, result: Any) -> None:
        """島に戻した荷の売りの、出した量と売れた量（アウトレットの分も終わった後）。"""
        for i, (order, party) in enumerate(book.sells):
            if not self.mine(good, party):
                continue
            word = "値下げ" if party.clearance else "ふだん"
            row = (1, order.quantity, result.sold[i] if result is not None else 0)
            self.add("returned", f"{good}|{word}", row)
            self.add("returned_by", f"{lp.regime_of(island)}|{lp.period(self.turn)}|{word}", row)

    def moved(self, world: Any) -> None:
        """島に戻した荷が売りに出ていた島×財の、このターンの値段の動き。"""
        for (number, good), before in self.prices.items():
            island = world.islands.get(number)
            if island is None or not island.has_economy or before <= 0:
                continue
            ratio = island.economy.prices.get(good, before) / before
            row = (1, int(ratio <= LOW), int(ratio > 1.001), round(ratio * 1000))
            self.add("price", f"{lp.regime_of(island)}|{lp.period(world.turn)}", row)
            self.add("price_goods", good, row)
        self.prices = {}

    def count(self, world: Any, defs: Any) -> None:
        self.moved(world)
        for island in world.islands.values():
            if not island.has_economy:
                continue
            regime = lp.regime_of(island)
            key = f"{regime}|{lp.period(world.turn)}"
            alive = sum(f.built and f.kind == TRADING for f in island.facilities)
            ends = [e for e in island.log if e.kind in sp.ENDS]
            gone = [e for e in ends if (e.args or {}).get("facility") == TRADING]
            broke = sum(e.kind == "facility_bankrupt" for e in gone)
            self.add("traders", key, (alive, broke, len(gone) - broke))
            for e in ends:
                if (e.args or {}).get("facility") != TRADING:
                    self.add("rivals", f"{e.kind}|{self.side(island, e.args or {}, world.turn, defs)}", (1,))
            if regime == "planned":
                self.shortages(island, lp.period(world.turn))
        self.places.clear()
        for island in world.islands.values():
            for f in island.facilities:
                if f.built:
                    self.places.setdefault((island.id, f.kind, *fac.position(f)), []).append((f.kind, f.recipe))

    def side(self, island: Any, args: dict, turn: int, defs: Any) -> str:
        """なくなった施設が、島に戻した荷と同じ財を作る側か、それを原料に買う側か。"""
        found = self.places.get((island.id, args.get("facility"), args.get("x"), args.get("y")), [])
        recipes = [defs.facilities[kind]["recipes"].get(recipe) or {} for kind, recipe in found]
        for name, part in (("作り手", "outputs"), ("買い手", "inputs")):
            goods = {g for r in recipes for g in r.get(part) or {}}
            if any(self.offered.get((island.id, g), -(10**9)) >= turn - sp.SIDE_TURNS for g in goods):
                return name
        return "ほか"

    def shortages(self, island: Any, period: str) -> None:
        """計画経済の島の、備えの買いで隠れた不足と、商社の輸入の荷の売れた量。"""
        own = island.scratch.get(traders.TRADER_SHORT, {})
        for m in island.markets:
            plain = max(0, m.demand - m.volume)
            unmet = m.unmet if m.unmet is not None else plain
            seen, true = (max(0, x - own.get(m.good, 0)) for x in (plain, unmet))
            if true > seen:
                self.add("hidden", f"{m.good}|{period}", (1, int(seen == 0), true - seen, true))
            if m.good in SEEN:
                sold = (m.sellers or {}).get(market_mod.GROUP_TRADER) or (0, 0)
                self.add("planned", f"{m.good}|{period}", (m.demand, true, sold[1]))


def main(argv: list[str]) -> int:
    name, _ = lp.take(argv, "--name")
    counts = Counts()
    counts.install()

    def build(arm: str, path: str | None) -> Game:
        game = make_game(arm, path)
        run = game.engine.run_turn

        def run_turn(world):
            counts.turn = world.turn + 1
            report = run(world)
            counts.count(world, game.defs)
            return report

        game.engine.run_turn = run_turn
        return game

    sp.make_game = build
    code = sp.main(argv)
    if os.path.exists(f"{name}.probe.json"):
        with open(f"{name}.probe.json", encoding="utf-8") as fh:
            out = json.load(fh)
        with open(f"{name}.probe.json", "w", encoding="utf-8") as fh:
            json.dump(out | counts.out, fh, ensure_ascii=False)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
