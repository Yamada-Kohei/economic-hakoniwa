"""計画経済の国の国営の商社の、外貨と自国のお金の出入りを 20 ターンごとに足す（loan_run.py の部品。計算は変えない）。

TABLE["名前|区切りの初めのターン"] = 計画経済の国の和（額は自国通貨 × 100 ÷ 物価指数）
- cells: 国×ターン、cash: 市場の段で注文を出す前の自国のお金、owed: ターンの終わりの銀行からの借り
- held・need・reserve・earn: 輸出の計画の、持つ外貨・1 段と設備の輸入に要る外貨・蓄えの目標・稼ぐ額
- bill: 直近に輸入に払った外貨の 1 か月の平均（全部の段。次の月の輸入の分として残す量）
- x_plan・x_rest: 圏で売れた輸出のうち、計画の分と売れ残りの分。returned: 島に戻した荷を公定価格で
- offer・moved: 圏に売りに出した荷と、そのうち売れた荷（圏の値段。FX-126 の数える所で見る）。offer:<財>・moved:<財> は財ごと
- owant:<財>・ogot:<財>: ほかの国の商社の輸入の注文で、買いたかった額と買えた額（圏の値段。計画経済の国が売る相手の買い）
- want<段>・room<段>・got<段>: 輸入で、買いたかった・扱える重さで頼めた・買えた額（圏の値段。段は外貨を使う順）
- cb: 中央銀行の外貨（預かりを除く）、deposit: 預かり、lent・borrowed: 融通の貸しと借り
- rate・rate_n: 決済通貨の、物価で割り引いたレートの和と数（大きいほど自国通貨が安い）
- late: 賃金か税を払い残した商社の数
- gdp: 1 か月の GDP の和。top: 国営の商社の借りが GDP の何か月分かの、一番大きい国の値（和でなく最大）
- one:<名前>:<国>: 国ごとの和（181〜400 ターン目と、401 ターン目から）。gdp・owed（商社の借り）・money（ターンの終わりの商社の手元の
  お金）・deposit（中央銀行に預けた外貨）・loss（国庫が埋めた残りの赤字）
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import arrears, banks, export_plan, facility_entity
from hakoniwa_core.modules import trade as stage
from hakoniwa_core.trade import blocs, fx_priority, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import BASIS, money_of

TABLE: dict[str, float] = {}
SPAN = 20
NOW: dict[str, int] = {"turn": 0}  # 今のターン（loan_run.py が書く）
SEEN: dict[int, int] = {}  # 国 → お金を書いたターン（市場の段で 1 度だけ）
CPI: dict[int, float] = {}  # 国 → 前のターンの物価指数（途中の段では、このターンの統計がまだない）


def note(island: Any, turn: int, label: str, value: float, people: bool = False) -> None:
    cpi = CPI.get(island.id, 0.0)
    if not value or (not cpi and not people):
        return
    key = f"{label}|{(turn - 1) // SPAN * SPAN + 1}"
    TABLE[key] = TABLE.get(key, 0) + (value if people else value * 100.0 / cpi)


def own(island: Any, currency: Any, amount: int) -> int:
    c = int(currency)
    return amount if c == island.id else fxrates.to_own(island, c, amount)


def attach(game: Any) -> None:
    update, close_stage, orders = export_plan.update, stage._Round._close, traders.home_orders
    free_unsold = stage._Round._free_unsold

    def watched(world, island, defs, config, turn, seen, *rest):
        planned = traders.is_planned(island)
        before = dict(export_plan.plans(island)) if planned else {}
        update(world, island, defs, config, turn, seen, *rest)
        if not planned:
            return
        state = export_plan.state_of(island)
        for label in ("held", "need", "reserve", "earn"):
            for c, amount in (state.get(label) or {}).items():
                note(island, turn, label, own(island, c, amount))
        for f in traders_of(island, config, turn):
            for c in traders.state_of(f).get("abroad", {}):
                if int(c) != island.id:  # 直近に輸入に払った額の平均（次の月の輸入の分として残す量）
                    note(island, turn, "bill", own(island, c, traders.abroad_average(f, int(c))))
        for good, by in seen["proceeds"].items():
            sold = seen["exported"].get(good, 0)
            for c, amount in by.items():
                value = own(island, c, amount)
                mine = value * min(sold, before.get(good, 0)) // sold if sold > 0 else 0
                note(island, turn, "x_plan", mine)
                note(island, turn, "x_rest", value - mine)
        for good, qty in seen["returned"].items():
            note(island, turn, "returned", money_of(island.economy.prices.get(good, 0), qty))

    def freed(self, good, offered, budgets):
        for order, ask, before in offered:
            island = self.world.islands[ask.island]
            bloc = blocs.find(self.world, traders.entry(ask.facility, good).get("bx"))
            if bloc is None:
                continue
            price = bloc.get("prices", {}).get(good, 0)
            moved = max(0, before - stock.total(ask.facility.stock, good))
            for label, qty in (("offer", order.quantity), ("moved", moved)):
                value = own(island, bloc["currency"], money_of(price, qty))
                note(island, self.turn, label, value)
                note(island, self.turn, f"{label}:{good}", value)
        return free_unsold(self, good, offered, budgets)

    def closed(self, *args):
        for (iid, _, good), by in self.fills.items():
            island = self.world.islands[iid]
            if not traders.is_planned(island):
                for bloc_id, fill in by.items():
                    bloc = blocs.find(self.world, bloc_id)
                    price = bloc.get("prices", {}).get(good, 0) if bloc is not None else 0
                    for label, qty in (("owant", fill.asked), ("ogot", fill.got)):
                        if price and qty:
                            value = own(island, bloc["currency"], money_of(price, qty))
                            note(island, self.turn, f"{label}:{good}", value)
                continue
            rank = fx_priority(self.defs, good)
            for bloc_id, fill in by.items():
                bloc = blocs.find(self.world, bloc_id)
                if bloc is None:
                    continue
                price = bloc.get("prices", {}).get(good, 0)
                for label, qty in (("want", fill.asked), ("room", fill.room), ("got", fill.got)):
                    value = own(island, bloc["currency"], money_of(price, qty))
                    note(island, self.turn, f"{label}{rank}", value)
        return close_stage(self, *args)

    def ordered(island, defs, config, turn):
        if turn == NOW["turn"] != SEEN.get(island.id) and traders.is_planned(island):
            SEEN[island.id] = turn
            for f in traders_of(island, config, turn):
                note(island, turn, "cash", ledger.money(island, facility_entity(f.id)))
        return orders(island, defs, config, turn)

    export_plan.update = watched
    stage._Round._close = closed
    stage._Round._free_unsold = freed
    traders.home_orders = ordered


def close(world: Any, config: Any) -> None:
    """ターンの終わりの持ち高。"""
    turn = world.turn
    for island in world.islands.values():
        CPI[island.id] = float(island.stats.get("cpi", 0) or 0)
        if not island.has_economy or not traders.is_planned(island):
            continue
        note(island, turn, "cells", 1, True)
        gdp, debt = island.stats.get("gdp", 0) or 0, 0
        money = put = 0
        note(island, turn, "gdp", gdp)
        claims = export_plan.deposited(island)
        for key, (amount, _) in fxmoney.holdings(island).get(ledger.CB, {}).items():
            mine = min(amount, claims.get(key, 0))
            note(island, turn, "cb", own(island, key, amount - mine))
            note(island, turn, "deposit", own(island, key, mine))
            put += own(island, key, mine)
        note(island, turn, "lent", island.stats.get("fx.swap.lent", 0))
        note(island, turn, "borrowed", island.stats.get("fx.swap.borrowed", 0))
        for f in traders_of(island, config):
            entity = facility_entity(f.id)
            loans = banks.loans_by_borrower(island, entity)
            owed = sum(banks.outstanding(island, x) for x in loans)
            debt += owed
            money += ledger.money(island, entity)
            note(island, turn, "owed", owed)
            if arrears.total(island, entity) or arrears.total(island, entity, arrears.TAX_ARREARS):
                note(island, turn, "late", 1, True)
        if gdp > 0:  # 一番借りの重い国（1 か月の GDP の何か月分か。和でなく最大）
            key = f"top|{(turn - 1) // SPAN * SPAN + 1}"
            TABLE[key] = max(TABLE.get(key, 0), debt / gdp)
        cpi = float(island.stats.get("cpi", 0) or 0)
        if turn > 180 and cpi:
            loss = island.stats.get("trade.loss_subsidies", 0) or 0
            whole = {"gdp": gdp, "owed": debt, "money": money, "deposit": put, "loss": loss}
            for label, value in whole.items():
                key = f"one:{label}:{island.id}|{401 if turn > 400 else 181}"
                TABLE[key] = TABLE.get(key, 0) + value * 100.0 / cpi
        for key in export_plan.state_of(island).get("need") or {}:
            other = world.islands.get(int(key))
            there = float(other.stats.get("cpi", 0) or 0) if other is not None else 0
            if cpi and there:
                rate = fxrates.rate(island, int(key)) / BASIS * there / cpi
                note(island, turn, "rate", rate, True)
                note(island, turn, "rate_n", 1, True)
