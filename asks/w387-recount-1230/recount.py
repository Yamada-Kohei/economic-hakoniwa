"""商社の扱える重さで止まる輸入の注文を、商社の建て増し（W-308 `trade.trader_expand`、2026-12-30 から既定で入）の
ある版で数え直す（台帳 W-387「得意な品と圏」を始めるかの材料）。計算は変えず、数えるだけ。

圏の重ね方（--pattern。o = 東西に重ねた 3 つ、p = 公開の世界のターン 330 の入り方）は、前の数え
（fx108-branch-1222）と同じ fx107_probe.py をそのまま使う。書く物: <名前>.json（simulate の --gate --out）と
<名前>.recount.json。鍵の期間は t1_60・t61_120・t121_300・t301_end。どれも計画経済でない島だけ（events と
receiver は、計画経済か〔planned / other〕も鍵に入れる）。額は初めの値段で数える。

- tried: 期間 → 商社が出した輸入の注文の額
- stopped: "わけ|期間" → そのうち、扱える重さで止まった注文（item["why"] が capacity）の額。わけは、その商社が
  このターンに建て増しを始めなかった（始めた）わけ（下の reason）。前の数えの「次の商社が開かなかったわけ」に当たる
- full: "high か low|期間" → 同じ額を、その商社がこのターンに実際に扱った重さが上限の 8 割以上（high）か
  未満（low）かで分けた物
- low_rest: "わけ|期間" → low の商社の、扱える重さで止まっていない注文の額を、板寄せの後のわけ（why_market、
  なければ why、なければ ok）で分けた物。外貨・売り手・船の不足で扱った量が 8 割に届かない形かを見る
- weights: "high か low|期間" → 注文が扱える重さで止まった商社×ターンの [数, 扱える重さの和, 輸入の注文の重さの和,
  実際に扱った重さの和（輸入と輸出）, 割り振りの前に輸出の荷のために引いた重さの和（手元の輸出の荷の全部。
  _allocate）, そのターンに実際に輸出した重さの和]（トン）。上限を使っていないのに注文が削られる形かを見る
- cut: 期間 → [引き合うのに、扱える重さで出せなかった量の額, 同じくお金で出せなかった量の額]
- traders: 期間 → [島×ターン, 動く商社の数の和, 規模の和, 規模が上限の商社の数の和, 工事中の数の和]
- turns: "わけ|期間" → 商社×ターン（止まった注文が無くても数える）
- events: "記録|施設の種類|planned か other|期間" → 件数（産出の無い施設の倒産・閉鎖・民営の開業）
- receiver: "施設の種類|planned か other|終わり方" → [件数, 差し押さえの月数の和]。終わり方は gone（消えた）、
  sold（差し押さえが解けて残った）、open（終わりまで続いた）。台帳 W-340 の大きさを見る

    python recount.py --pattern overlap3 --scenario plan --seed 1 --turns 480 --name recount-plan-o-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import measure, simulate, stock
from hakoniwa_core.economy import banks
from hakoniwa_core.economy.prices import construction_cost, initial_prices
from hakoniwa_core.modules import trade as trade_mod
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.trade import setup, traders, traders_of, weight
from hakoniwa_core.units import QUANTITY_SCALE, round_money

import fx107_probe as probe
from fx107_probe import add, period

YEAR = 12
FULL = 0.8
NEED = {  # 土台の値。違う版に当てたら止める
    "trade.trader_expand": True,
    "trade.fresh_bloc_choice": True,
    "trade.second_bloc_import": True,
    "trade.steady_import": True,
}
NO_OUTPUT = ("trading", "shipping", "port", "contractor", "transport", "stock_exchange")
LOGS = ("facility_bankrupt", "facility_closing", "facility_closed", "trader_opened")


class Book:
    def __init__(self, game: Any) -> None:
        self.defs, self.config = game.defs, game.config
        self.price0 = initial_prices(self.defs, self.config)
        self.why: dict[tuple[int, int], str] = {}
        self.cuts: list[tuple[int, str, int, int]] = []
        self.held: dict[tuple[int, int], list] = {}
        self.reserved: dict[tuple[int, int], int] = {}
        self.sent: dict[int, int] = {}
        self.out: dict[str, Any] = {
            k: {}
            for k in ("tried", "stopped", "full", "low_rest", "weights", "cut", "traders", "turns", "events", "receiver")
        }

    # --- 建て増さないわけ ---
    def install(self) -> None:
        expand, note = setup.expand, trade_mod._Round._note_missed
        allocate, exported = trade_mod._Round._allocate, traders.exported
        book = self

        def wrapped(island, ctx, planned, borrow, supplied):
            lent: dict[int, Any] = {}
            ready: dict[int, bool] = {}

            def borrow2(f, amount, earnings):
                lent[f.id] = borrow(f, amount, earnings)
                return lent[f.id]

            def supplied2(f):
                ready[f.id] = supplied(f)
                return ready[f.id]

            site = expand(island, ctx, planned, borrow2, supplied2)
            if not planned:
                book.reasons(island, ctx, site, lent, ready)
            return site

        def noted(rnd, island, f, entity, good, terms, cut_capacity, cut_money, currency):
            if terms.profit > 0 and not traders.is_planned(island):
                book.cuts.append((island.id, good, cut_capacity, cut_money))
            return note(rnd, island, f, entity, good, terms, cut_capacity, cut_money, currency)

        def allocated(rnd):
            for i in rnd.ids:
                island = rnd.world.islands[i]
                for f in traders_of(island, rnd.config, rnd.turn):
                    book.reserved[i, f.id] = sum(
                        weight(rnd.defs, good, stock.total(f.stock, good))
                        for good, item in traders.goods_of(f).items()
                        if item.get("dir") == traders.EXPORT
                    )
            return allocate(rnd)

        def sent(f, good, qty, *rest, **more):
            book.sent[id(f)] = book.sent.get(id(f), 0) + weight(book.defs, good, qty)
            return exported(f, good, qty, *rest, **more)

        setup.expand = wrapped
        trade_mod._Round._note_missed = noted
        trade_mod._Round._allocate = allocated
        traders.exported = sent

    def reasons(self, island, ctx, site, lent, ready) -> None:
        config = self.config
        turns = config.get("trade.entry_turns")
        limit = config.get("trade.trader_max_size")
        started = fac.expansion_of(site) if site is not None else None
        current = [f for f in traders_of(island, config) if not traders.awaiting_cargo(f)]
        young = any(len(traders.state_of(f).get("volume", [])) < turns for f in current)
        wage = island.economy.average_wage or config.get("labor.initial_wage")
        kind = config.get("trade.trader_facility")
        cost = round_money(construction_cost(self.defs, kind, island.economy.prices, wage))
        amount = cost + cost // 10
        own = 1 - config.get("loans.trade_ratio")
        line = banks.entry_rate(island, self.defs, config)
        for f in current:
            size, works = fac.size_of(f), fac.pending_expansions(island, f)
            history = traders.missed_capacity(f)
            if f.id == started:
                why = "start"
            elif "closing" in f.economy or "foreclosed" in f.economy:
                why = "closing"
            elif size >= limit:
                why = "max_size"
            elif works:
                why = "works"
            elif young:
                why = "young"
            elif len(history) < turns:
                why = "short_record"
            elif sum(1 for p, _ in history if p > 0) * 2 < turns:
                why = "seldom"
            else:
                profit = sum(p for p, _ in history) // len(history)
                capital = amount + round_money(sum(c for _, c in history) // len(history) * own)
                if profit * YEAR / max(1, capital) <= line:
                    why = "low_yield"
                elif started is not None:
                    why = "next"  # 島で 1 ターンに 1 社まで
                elif ready.get(f.id) is False:
                    why = "materials"
                elif f.owner != OWNER_PRIVATE:
                    why = "budget"
                elif f.id not in lent:
                    why = "margin"  # 営業利益の記録がそろわない
                elif lent[f.id] is None:
                    why = "loans"
                else:
                    why = "equity"
            self.why[island.id, f.id] = why

    # --- 1 ターンの数え ---
    def before(self) -> None:
        for table in (self.why, self.cuts, self.reserved, self.sent):
            table.clear()

    def after(self, world) -> None:
        turn, p, out, config = world.turn, period(world.turn), self.out, self.config
        limit = config.get("trade.trader_max_size")
        for island_id, good, cap, money in self.cuts:
            if world.islands[island_id].has_economy:
                cell, price = out["cut"].setdefault(p, [0.0, 0.0]), self.price0.get(good, 0) / QUANTITY_SCALE
                cell[0] += cap * price
                cell[1] += money * price
        seen = set()
        for island in world.islands.values():
            if not island.has_economy:
                continue
            planned = traders.is_planned(island)
            group = "planned" if planned else "other"
            for entry in island.log:
                kind = (entry.args or {}).get("facility")
                if entry.kind in LOGS and (kind in NO_OUTPUT or entry.kind == "trader_opened"):
                    add(out["events"], f"{entry.kind}|{kind or 'trading'}|{group}|{p}", 1)
            alive = {}
            for f in island.facilities:
                if f.kind in NO_OUTPUT:
                    alive[f.id] = f
                    if "foreclosed" in f.economy:
                        seen.add((island.id, f.id))
                        self.held.setdefault((island.id, f.id), [f.kind, group, 0])[2] += 1
            for key in [k for k in self.held if k[0] == island.id and k not in seen]:
                kind, grp, months = self.held.pop(key)
                self.close(kind, grp, "sold" if key[1] in alive else "gone", months)
            if planned:
                continue
            row = out["traders"].setdefault(p, [0, 0, 0, 0, 0])
            row[0] += 1
            for f in traders_of(island, config):
                size = fac.size_of(f)
                row[1] += 1
                row[2] += size
                row[3] += size >= limit
                row[4] += fac.pending_expansions(island, f)
                self.trader(island, f, turn, p)

    def trader(self, island, f, turn: int, p: str) -> None:
        out = self.out
        stopped, rest, load = 0.0, {}, 0.0
        for good, item in traders.goods_of(f).items():
            row = item.get(traders.IMPORT_TRY)
            if not row or row[0] != turn:
                continue
            amount = row[1] * self.price0.get(good, 0) / QUANTITY_SCALE
            add(out["tried"], p, amount)
            load += weight(self.defs, good, row[1])
            if item.get("why") == trade_mod.WHY_CAPACITY:
                stopped += amount
            else:
                add(rest, item.get(trade_mod.MARKET_WHY) or item.get("why") or "ok", amount)
        why = self.why.get((island.id, f.id), "none")
        add(out["turns"], f"{why}|{p}", 1)
        if not stopped:
            return
        add(out["stopped"], f"{why}|{p}", stopped)
        handled, room = (traders.state_of(f).get("volume") or [0])[-1], traders.capacity(self.config, f)
        done = handled / max(1, room)
        side = f"{'high' if done >= FULL else 'low'}|{p}"
        add(out["full"], side, stopped)
        cell = out["weights"].setdefault(side, [0, 0.0, 0.0, 0.0, 0.0, 0.0])
        cell[0] += 1
        held = min(room, self.reserved.get((island.id, f.id), 0))
        for i, value in enumerate((room, load, handled, held, self.sent.get(id(f), 0)), 1):
            cell[i] += value / QUANTITY_SCALE
        if done < FULL:
            for reason, amount in rest.items():
                add(out["low_rest"], f"{reason}|{p}", amount)

    def close(self, kind: str, group: str, end: str, months: int) -> None:
        cell = self.out["receiver"].setdefault(f"{kind}|{group}|{end}", [0, 0])
        cell[0] += 1
        cell[1] += months


def main(argv: list[str]) -> int:
    pattern, rest = probe.take(argv, "--pattern", "overlap3")
    name, rest = probe.take(rest, "--name")
    if pattern not in ("overlap3", "public") or not name:
        print("--pattern overlap3|public と --name が要る", file=sys.stderr)
        return 2
    measure.plan_trade = probe.overlapped_plan(pattern)
    original, box = simulate.load_game, []

    def load_game(path=None):
        game = original(path)
        for key, value in NEED.items():
            if game.config.get(key) != value:
                raise SystemExit(f"土台が違う: {key} = {game.config.get(key)!r}（{value!r} のはず）")
        book = Book(game)
        book.install()
        box.append(book)
        run = game.engine.run_turn

        def run_turn(world):
            book.before()
            report = run(world)
            book.after(world)
            book.turn = world.turn
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    book = box[0]
    for kind, group, months in book.held.values():
        book.close(kind, group, "open", months)
    out = book.out | {"pattern": pattern, "args": rest, "last": book.turn}
    with open(f"{name}.recount.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, name, book.turn, "ターン")
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".recount.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
