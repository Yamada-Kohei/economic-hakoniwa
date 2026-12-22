"""貿易の段の小さな直し 2 つを、一緒に入にして測る台本（包み unmet-return-1223）。

腕（--arm）:

- off: 2 つとも切
- both: 2 つとも入
  - trade.unmet_without_stockpile（FX-113、台帳 W-378）: 計画経済の商社の輸入の決めと国の返事が、島で買えなかった量を、
    国の備えの買い足しを除いて数える
  - trade.returned_cargo_keeps（FX-20、台帳 W-381）: 圏で売れ残って島に戻した輸出の荷のうち、「今夜捨てられる分」とみるのは
    傷む分だけにする

ほかの設定はどの腕も同じで、版の既定のまま（PR #940 の 4 つと PR #936 の 2 つは入）。数える物は clgr-flow-1223 の台本
（shared_probe.py・line_part.py）のままで、{name}.probe.json に次の欄を足す（読むだけで、計算は変えない）:

- hidden: "財|period" → [隠れた島×ターン, うち不足が 0 に見えていた数, 隠れた量, 本当に買えなかった量]（計画経済の島。隠れた =
  備えの買いを引かないと不足が小さく見える。どちらの腕も同じ物差しで数える）
- planned: "財|period" → [買いたかった量, 本当に買えなかった量, 商社の輸入の荷の売れた量]（計画経済の島。穀物・石炭・鉄鉱石・
  石油燃料・化学品）
- returned: "財|傷む か 傷まない" → [注文の数, 出した量, いったん約定した量, 残った約定の量, 取り消された注文の数]（島に戻した荷。
  傷む = 今夜捨てられる分のある注文）
- returned_by: "体制|period" → [注文の数, 出した量, 残った約定の量]（同じ荷。体制は market・mixed・planned・other）
- traders: "体制|period" → [商社×ターン, 倒産, 撤退]
- rivals: "倒産か撤退|作り手・買い手・ほか" → 数（商社のほかの施設。その前の 24 ターンに、作る財が島に戻した荷として売りに出て
  いれば作り手、原料が出ていれば買い手、両方なら作り手に数える）

    python pair_probe.py --arm off|both --scenario plan --seed 1 --turns 500 --name unrt-both-full-plan-s1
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
ARMS = {"off": (), "both": FIXES}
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
        self.out: dict[str, Any] = {k: {} for k in ("hidden", "planned", "returned", "returned_by", "traders", "rivals")}
        self.turn = 1
        self.sent: dict[tuple[int, str], int] = {}  # 今の島の (施設, 財) → 戻した荷のうち今夜捨てられる量
        self.before: tuple[int, list[int]] = (0, [])  # (約定の結果の id, 回す前の売りごとの約定の量)
        self.offered: dict[tuple[int, str], int] = {}  # (島, 財) → 戻した荷が売りに出た最後のターン
        self.places: dict[tuple, list[tuple[str, str]]] = {}  # 前のターンの終わりの場所 → [(施設の種類, 作り方)]

    def add(self, table: str, key: str, values: tuple) -> None:
        row = self.out[table].setdefault(key, [0] * len(values))
        for i, v in enumerate(values):
            row[i] += v

    def install(self) -> None:
        me = self
        home, market = traders.home_orders, market_mod.Market
        late, settle = market._late_to_eaters.__func__, market._settle

        def home_orders(island, defs, config, turn):
            found = home(island, defs, config, turn)
            me.sent = {}
            for o in found:
                if o.side != "sell" or o.limit is not None or o.clearance:
                    continue
                item = traders.goods_of(o.facility).get(o.good) or {}
                if item.get("dir") == traders.EXPORT:
                    spoils = stock.expiring(o.facility.stock, o.good, turn, defs.goods)
                    me.sent[o.facility.id, o.good] = spoils
                    me.offered[island.id, o.good] = turn
            return found

        def late_to_eaters(cls, book, result):
            me.before = (id(result), list(result.sold))
            return late(cls, book, result)

        def settled(this, island, ctx, good, book, result, *args, **kwargs):
            if me.before[0] == id(result):
                me.returned(island, good, book, me.before[1], result.sold)
            me.before = (0, [])
            return settle(this, island, ctx, good, book, result, *args, **kwargs)

        traders.home_orders = home_orders
        market._late_to_eaters = classmethod(late_to_eaters)
        market._settle = settled

    def returned(self, island: Any, good: str, book: Any, first: list[int], kept: list[int]) -> None:
        """島に戻した荷の売りの、いったん約定した量と、ほかの売りに回した後に残った量。"""
        for i, (order, party) in enumerate(book.sells):
            f = party.facility
            if f is None or order.limit is not None or (f.id, good) not in self.sent:
                continue
            spoils = self.sent[f.id, good] > 0 and not party.keeps
            row = (1, order.quantity, first[i], kept[i], int(first[i] > kept[i]))
            self.add("returned", f"{good}|{'傷む' if spoils else '傷まない'}", row)
            self.add("returned_by", f"{lp.regime_of(island)}|{lp.period(self.turn)}", (1, order.quantity, kept[i]))

    def count(self, world: Any, defs: Any) -> None:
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
