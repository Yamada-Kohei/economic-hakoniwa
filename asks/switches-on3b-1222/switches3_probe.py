"""既定が切の切り替え 15 個を入にする前の、今の main に合わせた比べ直し（switches-on3b-1222。
switches-on3-1222 に、途中から入にした後の記録 After を足した物。計算と線は同じ）。

土台は、置いたときの main の既定のまま: FX-102（W-352 `fx.import_due_bid`）と MI-70
（`automation.aluminium_versions`）が入、E35（FM-88 `recycling.enabled`）が切。違えば止める
（E35 は 15 個より後に main へ入るので、「両方入」と「E35 だけ切」は E35 の側が比べる）。15 個は
game.yaml では切で、台本が腕のとおりに値を替える。計算は変えない（読むだけ）。

- 腕: --arm off（15 個とも切）、on（15 個とも入）、mid（切で回した世界を途中のターンから 15 個とも入に
  する。--turns 500 なら 301、300 なら 151 ターン目から。もう動いている公開の世界で入にするのと同じ
  形）、w354（`trade.order_funding` だけ入）、w349（`trade.bloc_average_buyers` だけ入）。w354 と
  w349 は、ネオンの見直し #9665 の 2 節「FX-102 が
  入の main で比べ直す（W-354 の FX-103 は要る、W-349 の FX-101 は勧める）」の分
- 数える物（どの腕も同じ。数え方は前の測りの台本と同じ）:
  - world: 最後の 50 ターンの平均の実質 GDP（島の GDP ÷ 物価指数 × 100 の合計）、最後のターンの
    人口・物価指数（島の平均）、飢えで亡くなった人。崩れの数は simulate の出力（switches-on2-1221
    と同じ）
  - ships: 船の前注文・不履行・差し押さえ・船の不足（w354-ship-funding2-1221 と同じ）
  - bloc: 圏の値段・買い手のいない財の輸出の荷・圏で約定した量（w349-bloc-buyers2-1220 と同じ）
  - cargo: 取り壊した商社に宛てて着き、代金なしで国の倉庫に入った荷（w351-receiver-cargo-1219 と
    同じ）
  - food: 好みの食料と穀物が足りないのに値段が動かない島×ターン、食べられた割合が 0.95 未満の
    島×ターン（fm91-entry-spare-1221 と同じ）
  - fac: 施設の種類ごとの施設×ターンと稼働率の和、民営の参入（同じ）
  - made・price_end: 財ごとの産出の和と、最後のターンの値段 ÷ 初めの値段（計画経済でない島の
    中央値）
  - used: 15 個の切り替えが、それぞれ実際に効いた場面の数（下の Used）。入の腕で 0 の物は、線に
    届いても「確かめられていない」と分けて書く（e35-mi70-1221 で、入にした MI-70 の施設が 16 組とも
    0 だったため）。土台の MI-70（アルミ版の自動化の施設×ターン）も base_used に数える
  - track: ターンごとの [実質 GDP の合計, 物価指数の島の平均, 人口, 飢えで亡くなった人]（途中から入に
    したときの動きを見る）
  - after: どの腕も、途中から入の腕が入にするターン（500 なら 301、300 なら 151）で切った数（ネオンの
    見直し #9741 の 1）。その後だけの崩れ・層ごとの飢え・食品工場と、前後の 36 ターンの 1 ターン
    ずつの記録（参入・層ごとの飢え・圏の約定・商社の差し押さえと手元の荷・ログ）
  - 見張り: 輸入の額 ÷ 物価指数、PO-73 の化学品（switches-on2-1221 と同じ）、ログの種類ごとの数、
    参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。部品 unmet_reference.py
    と同じ数え方）

    python switches3_probe.py --arm off|on|mid|w354|w349 --scenario plan --seed 1 --turns 500 \\
        --name sw3b-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import founding, gate, ledger, simulate, stock
from hakoniwa_core.economy import SEIZED, banks, facility_entity
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.modules import banking as banking_mod
from hakoniwa_core.modules import firms as firms_mod
from hakoniwa_core.modules import market as mk
from hakoniwa_core.modules import trade as trade_mod
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.trade import (
    blocs,
    orders,
    port_of,
    shipping_of,
    ships,
    started,
    traders,
    traders_of,
)
from hakoniwa_core.units import money_of

# どの腕でも同じ土台（名前, main の既定の値。違えば止める）
BASE = (
    ("fx.import_due_bid", True),
    ("automation.aluminium_versions", True),
    ("recycling.enabled", False),
)
MK54 = "market.food_unmet_signal"
# 入にする切り替え（名前, 入の値, 台帳の番号と決まり）
SWITCHES = (
    ("firms.receiver_awaits_cargo", True, "W-351 FM-83"),
    ("trade.bloc_average_buyers", True, "W-349 FX-101"),
    ("trade.order_funding", True, "W-354 FX-103"),
    ("loans.pledge_keep_food", True, "W-238 BK-58"),
    ("household.food_within_budget", True, "W-238 MK-55"),
    ("power.owners_keep_food", True, "W-238 LB-50"),
    ("firms.small_entry.enabled", True, "W-288 FM-85"),
    ("household.food_share_pass", True, "W-279 LB-49"),
    ("firms.closing_repay.enabled", True, "W-80 FM-89"),
    ("firms.grid_hookup", True, "W-356 FM-84"),
    ("founding.carried_inputs.chemicals", 30, "PO-73"),
    ("housing.eviction.enabled", True, "W-287 PO-74"),
    ("trade.reexport_unsold_imports", True, "台帳 C4 FX-105"),
    (MK54, True, "W-355 MK-54"),
    ("firms.entry_spare", True, "W-355 FM-91"),
)
ARMS = {
    "off": (),
    "on": tuple((name, value) for name, value, _ in SWITCHES),
    "mid": tuple((name, value) for name, value, _ in SWITCHES),
    "w354": (("trade.order_funding", True),),
    "w349": (("trade.bloc_average_buyers", True),),
}
# mid の腕で 15 個を入にするターン（--turns → このターンの計算から入。--flip で替えられる）
FLIP = {500: 301, 300: 151}
# 切り替えの名前（Used の数える物の鍵。game.yaml の名前のまま）
AWAIT, AVERAGE, ORDERS, KEEP, WITHIN, OWNERS, SMALL, PASS, REPAY, HOOKUP, CARRY, EVICT, REEXPORT = (
    name for name, _, _ in SWITCHES[:13]
)
SPARE = SWITCHES[14][0]
ALU_AUTO = "aluminium_automated"  # MI-70 の作り方
MILLI = 1000
SHARE = 0.10  # 好みの食料の止まった量が約定量のこの割合以上
RISE = 0.01  # 次のターンの値段がこの割合以上上がらなければ「動かない」
GRAIN = "grain"
GRAIN_SHORT = 0.15  # 穀物が買いたい量のこの割合以上足りない
GRAIN_RISE = 0.02
MILL = "textile_mill"
CHEM = "chemicals"


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def period(t: int) -> str:
    return "t1_60" if t <= 60 else "t61_120" if t <= 120 else "t121_end"


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def set_switch(raw: dict, path: str, value: Any) -> None:
    """game.yaml の値を 1 つ替える。名前が無いか型が違えば止める（書き間違いのまま回さない）。"""
    keys = path.split(".")
    d = raw
    for k in keys[:-1]:
        d = d[k]
    if keys[-1] not in d:
        raise KeyError(path)
    old = d[keys[-1]]
    if isinstance(old, bool) != isinstance(value, bool) or not isinstance(value, type(old)):
        raise TypeError(f"{path}: {old!r} → {value!r}")
    d[keys[-1]] = value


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


class Unmet:
    def __init__(self, market: Any) -> None:
        self.market = market
        # 戻り値の dict の id → (その dict, {分け: [注文した量, 約定した量]})。毎ターン空にする
        self.side: dict[int, tuple] = {}
        self.out: dict[str, dict] = {k: {} for k in UNMET_KEYS}

    def install(self) -> None:
        market = self.market
        original = market._by_group
        side = self.side
        kinds = {market.FACILITY: "inputs", market.SITE: "build", market.REPAIR: "repair"}

        def by_group(config, book, filled, result=None):
            if result is None:
                res = original(config, book, filled)
            else:
                res = original(config, book, filled, result)
            cats: dict[str, list[int]] = {}
            for k, (order, party) in enumerate(book):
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

    def new_turn(self) -> None:
        self.side.clear()

    def island(self, island: Any, key: str, start: dict, food_goods: set[str]) -> None:
        out = self.out
        add(out["unmet_islands"], key, 1)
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
            add(out["unmet_sum"], k2, share)
            add(out["unmet_n"], k2, 1)
            add(out["unmet_want_real"], k2, want_v)
            add(out["unmet_got_real"], k2, got_v)
            for tail in TAILS:
                if share * 100 >= tail:
                    add(out[f"unmet_tail{tail}"], k2, 1)


# --- 船（w354-ship-funding2-1221 と同じ数え方） --------------------------------------------------


class Ships:
    def __init__(self) -> None:
        self.out: dict[str, Any] = {
            "orders_private": 0,
            "orders_state": 0,
            "ordered_ships": 0.0,
            "delivered_ships": 0.0,
            "defaulted": 0,  # 買い手が払えずに取り消した前注文（線）
            "defaulted_ships": 0.0,
            "defaulted_paid_share": 0.0,
            "defaulted_private": 0,
            "defaulted_state": 0,
            "defaulted_unknown": 0,
            "defaulted_gone": 0,
            "late_cancelled": 0,
            "refused_private_turns": 0,
            "refused_state_turns": 0,
            "seized_private": 0,
            "seized_state": 0,
            "working_loans": 0,
            "working_lent": 0,
            "owner_injected": 0,
            "ship_short_turns": 0,  # 船が足りずに荷を残した島×ターン（線）
            "no_shipping_turns": 0,
            "fleet_sum": 0.0,
            "fleet_end": 0.0,
            "events": [],  # 不履行と差し押さえの記録（はじめの 200 件）
        }
        self.turn = 0
        self.seized_before: set[tuple[int, int]] = set()
        self.placed_by: dict[tuple[int, int], bool] = {}  # (島, 施設) → 注文したときに民営だったか
        self.entities: set[str] = set()

    def note(self, kind: str, **args: Any) -> None:
        if len(self.out["events"]) < 200:
            self.out["events"].append({"kind": kind, "turn": self.turn, **args})

    def install(self) -> None:
        me, out = self, self.out
        original_place = orders.place

        def place(island, defs, config, f, turn):
            want = (
                orders.order_wanted(island, config, f, turn)
                if orders.yards(island, defs, config)
                else 0
            )
            qty = original_place(island, defs, config, f, turn)
            private = f.owner == OWNER_PRIVATE
            if qty > 0:
                me.placed_by[(island.id, f.id)] = private
                out["orders_private" if private else "orders_state"] += 1
                out["ordered_ships"] += qty / MILLI
            elif qty == 0 and want > 0:
                out["refused_private_turns" if private else "refused_state_turns"] += 1
            return qty

        orders.place = place
        original_cancel = orders._cancel

        def cancel(island, config, yard, o, refund, claims=None):
            if refund:
                out["late_cancelled"] += 1
            else:
                value = money_of(o["price"], o["qty"])
                share = o["paid"] / value if value > 0 else 0.0
                out["defaulted"] += 1
                out["defaulted_ships"] += o["qty"] / MILLI
                out["defaulted_paid_share"] += share
                buyer = island.facility(o["buyer"])
                if buyer is not None:
                    private = buyer.owner == OWNER_PRIVATE
                else:
                    out["defaulted_gone"] += 1
                    private = me.placed_by.get((island.id, o["buyer"]))
                if private is None:
                    out["defaulted_unknown"] += 1
                else:
                    out["defaulted_private" if private else "defaulted_state"] += 1
                me.note(
                    "defaulted",
                    island=island.id,
                    ships=o["qty"] / MILLI,
                    paid_share=round(share, 3),
                    private=private,
                    buyer_gone=buyer is None,
                )
            return original_cancel(island, config, yard, o, refund, claims)

        orders._cancel = cancel
        original_deliver = orders._deliver

        def deliver(island, defs, config, yard, o):
            out["delivered_ships"] += o["qty"] / MILLI
            return original_deliver(island, defs, config, yard, o)

        orders._deliver = deliver
        original_lend = banks.lend

        def lend(island, bank, borrower, amount, purpose, *args, **kwargs):
            if purpose == banks.WORKING and borrower in me.entities:
                out["working_loans"] += 1
                out["working_lent"] += amount
            return original_lend(island, bank, borrower, amount, purpose, *args, **kwargs)

        banks.lend = lend
        original_inject = banking_mod.Banking._inject

        def inject(island, f, payer, amount):
            entity = facility_entity(f.id)
            if entity not in me.entities:
                return original_inject(island, f, payer, amount)
            have = ledger.money(island, entity)
            original_inject(island, f, payer, amount)
            out["owner_injected"] += ledger.money(island, entity) - have
            return None

        banking_mod.Banking._inject = staticmethod(inject)

    def before(self, world: Any, config: Any) -> None:
        self.turn = world.turn + 1
        self.entities.clear()
        for island in world.islands.values():
            f = shipping_of(island, config)
            if f is not None:
                self.entities.add(facility_entity(f.id))

    def after(self, world: Any, config: Any) -> None:
        out = self.out
        fleet = 0.0
        for island in world.islands.values():
            if not island.has_economy:
                continue
            f = shipping_of(island, config)
            if f is not None:
                fleet += ships.fleet(f) / MILLI
                history = f.economy.get("ships_short", [])
                if history and history[-1]:
                    out["ship_short_turns"] += 1
                if SEIZED in f.economy:
                    key = (island.id, f.id)
                    if key not in self.seized_before:
                        self.seized_before.add(key)
                        private = f.owner == OWNER_PRIVATE
                        out["seized_private" if private else "seized_state"] += 1
                        self.note("shipping_seized", island=island.id, private=private)
            elif started(island) and port_of(island, config) is not None:
                out["no_shipping_turns"] += 1
        out["fleet_sum"] += fleet
        out["fleet_end"] = fleet


# --- 圏の値段（w349-bloc-buyers2-1220 と同じ数え方） ----------------------------------------------


class Bloc:
    def __init__(self) -> None:
        self.out: dict[str, Any] = {
            "blocs": 0,
            "priced_turns": 0,
            "stale_turns": 0,
            "dropped": 0,
            "no_buyer_stock": 0.0,  # 輸出先の圏で買い手のいない財の輸出の荷（トン×ターン。線）
            "unsold_export": 0.0,
            "bloc_volume": 0.0,  # 圏で約定した量（トン。線）
            "bloc_value": 0.0,
        }
        self.prices: dict[int, set[str]] = {}

    @staticmethod
    def _users(island: Any) -> set[str]:
        return {
            r.good
            for r in island.markets
            if r.demand - r.buyers.get(mk.GROUP_TRADER, (0, 0))[0] > 0
        }

    def before(self, world: Any) -> None:
        self.prices = {b["id"]: set(b["prices"]) for b in blocs.blocs(world)}

    def after(self, world: Any, config: Any) -> None:
        out = self.out
        clearance = config.get("trade.clearance_turns")
        users = {i: self._users(island) for i, island in world.islands.items()}
        wanted: dict[int, set[str]] = {}  # 圏 → 買い手のいる財（商社のほかの買い手か圏の買い）
        found = blocs.blocs(world)
        out["blocs"] = max(out["blocs"], len(found))
        for b in found:
            want = {g for g, d in b["demand"].items() if d}
            for m in b["members"]:
                want |= users.get(m, set())
            wanted[b["id"]] = want
            for g in b["prices"]:
                out["priced_turns"] += 1
                if g not in want:
                    out["stale_turns"] += 1
            out["dropped"] += len(self.prices.get(b["id"], set()) - set(b["prices"]))
            for g, v in b["volume"].items():
                out["bloc_volume"] += v / 1000
                out["bloc_value"] += v * b["prices"].get(g, 0) / 1000
        for island in world.islands.values():
            if not island.has_economy:
                continue
            for f in traders_of(island, config):
                for good, item in traders.goods_of(f).items():
                    if item.get("dir") != traders.EXPORT:
                        continue
                    held = stock.total(f.stock, good)
                    if held <= 0:
                        continue
                    bx = item.get("bx")
                    if bx is not None and good not in wanted.get(bx, set()):
                        out["no_buyer_stock"] += held / 1000
                    if item.get("age", 0) >= clearance:
                        out["unsold_export"] += held / 1000


# --- 取り壊した商社の荷（w351-receiver-cargo-1219 と同じ数え方） ---------------------------


class Cargo:
    def __init__(self) -> None:
        self.out: dict[str, Any] = {
            "trader_seized_turns": 0,
            "trader_seizures": 0,
            "trader_demolished": 0,
            "demolished_with_cargo": 0,
            "demolished_cargo_qty": 0.0,
            "cargo_lost_shipments": 0,
            "cargo_lost_qty": 0.0,
            "cargo_lost_value": 0.0,  # 代金なしで国の倉庫に入った荷の値打ち（線）
            "awaiting_started": 0,
            "awaiting_turns": 0,
            "awaiting_capped": 0,
            "no_trader_turns": 0,
            "trader_reopened": 0,
        }
        self.seized_before: set[tuple[int, int]] = set()

    @staticmethod
    def _is_trader(config: Any, f: Any) -> bool:
        return f is not None and f.kind == config.get("trade.trader_facility")

    def install(self) -> None:
        me, out = self, self.out
        original_deliver = trade_mod._Round._deliver

        def deliver(round_, island, s, port):
            fid = s.get("facility")
            if fid is not None and not me._is_trader(round_.config, island.facility(fid)):
                qty = sum(q for _, q in s["batches"])
                price = island.economy.prices.get(s["good"], 0)
                out["cargo_lost_shipments"] += 1
                out["cargo_lost_qty"] += qty / 1000
                out["cargo_lost_value"] += money_of(price, qty)
            return original_deliver(round_, island, s, port)

        trade_mod._Round._deliver = deliver
        original_foreclosures = firms_mod.EntryExit._foreclosures

        def foreclosures(module, island, ctx):
            config = ctx.config
            watch = {
                f.id: (traders.cargo_in_transit(f), traders.awaiting_cargo(f))
                for f in island.facilities
                if me._is_trader(config, f) and isinstance(f.economy.get(SEIZED), dict)
            }
            result = original_foreclosures(module, island, ctx)
            alive = {f.id for f in island.facilities}
            for fid, (cargo, waiting) in watch.items():
                if fid in alive:
                    continue
                out["trader_demolished"] += 1
                if cargo > 0:
                    out["demolished_with_cargo"] += 1
                    out["demolished_cargo_qty"] += cargo / 1000
                    if waiting:
                        out["awaiting_capped"] += 1
            return result

        firms_mod.EntryExit._foreclosures = foreclosures

    def after(self, world: Any, config: Any) -> None:
        out = self.out
        turn = world.turn
        for island in world.islands.values():
            if not island.has_economy:
                continue
            started_waiting = island.stats.get("firms.receiver_awaiting_cargo", 0)
            out["awaiting_started"] += int(started_waiting or 0)
            for e in island.log:
                if e.kind in ("trader_opened", "trader_opened_state"):
                    out["trader_reopened"] += 1
            for f in island.facilities:
                if not self._is_trader(config, f) or not isinstance(f.economy.get(SEIZED), dict):
                    continue
                out["trader_seized_turns"] += 1
                key = (island.id, f.id)
                if key not in self.seized_before:
                    self.seized_before.add(key)
                    out["trader_seizures"] += 1
                if traders.awaiting_cargo(f):
                    out["awaiting_turns"] += 1
            if started(island) and port_of(island, config) is not None:
                working = [
                    f for f in traders_of(island, config, turn + 1) if not traders.awaiting_cargo(f)
                ]
                if not working:
                    out["no_trader_turns"] += 1


# --- 食料（fm91-entry-spare-1221 と同じ数え方） ---------------------------------------------


class Food:
    """好みの食料が取り分で止まった量は、切でも MK-54 と同じ式で数える（市場には渡さない）。"""

    def __init__(self, signal: bool, used: Used) -> None:
        self.signal = signal
        self.used = used
        self.out: dict[str, Any] = {
            "pref_short": {},  # "good|period|grp" → 止まった量が約定量の 1 割以上の島×ターン
            "pref_stuck": {},  # 同じうち次のターンの値段が 1% 以上上がらなかった物
            "grain_short": {},  # "period" → 穀物が 15% 以上足りない島×ターン（計画経済を除く）
            "grain_stuck": {},  # 同じうち次のターンの値段が 2% 以上上がらなかった物
            "underfed": {},  # "grp|period" → 食べられた割合 0.95 未満の島×ターン
        }
        self.captured: dict[int, dict[str, int]] = {}
        self.last: dict[int, dict] = {}

    def install(self) -> None:
        me = self
        original = mk.Market._food_unplaced

        def food_unplaced(island, menu, more, ordered, left):
            got = {}
            for good, qty in more.items():
                extra = qty - max(0, left.get(good, 0) - ordered.get(good, 0))
                if extra > 0:
                    got[good] = extra
            me.captured[island.id] = got
            me.used.passed(island, left)
            if me.signal:
                original(island, menu, more, ordered, left)

        mk.Market._food_unplaced = staticmethod(food_unplaced)
        # 切でも止まった量を数える（記録だけ。上の food_unplaced が市場に渡さない）
        mk.food_unmet_signal_on = lambda config: True

    def new_turn(self) -> None:
        self.captured.clear()

    def island(self, island: Any, t: int, grp: str, food_goods: set[str]) -> None:
        out = self.out
        i = island.id
        p = period(t)
        pp = period(t - 1) if t > 1 else p
        recs = {r.good: r for r in island.markets if r.good in food_goods}
        ext = self.captured.get(i, {})
        prev = self.last.get(i, {})
        for g, (extra, volume, price) in prev.get("pref", {}).items():
            now = recs.get(g)
            if now is None or extra < SHARE * max(volume, 1):
                continue
            add(out["pref_short"], f"{g}|{pp}|{grp}", 1)
            if now.price < price * (1 + RISE):
                add(out["pref_stuck"], f"{g}|{pp}|{grp}", 1)
        grain_prev = prev.get("grain")
        if grain_prev is not None and GRAIN in recs:
            add(out["grain_short"], pp, 1)
            if recs[GRAIN].price < grain_prev * (1 + GRAIN_RISE):
                add(out["grain_stuck"], pp, 1)
        state: dict = {"pref": {}}
        for g, r in recs.items():
            if ext.get(g, 0) > 0:
                state["pref"][g] = (ext[g], r.volume, r.price)
        r = recs.get(GRAIN)
        if r is not None and grp != "planned":
            demand = r.demand - (ext.get(GRAIN, 0) if self.signal else 0)
            if demand > 0 and demand - r.supply >= GRAIN_SHORT * demand:
                state["grain"] = r.price
        self.last[i] = state
        ratio = island.stats.get("food.ratio")
        if ratio is not None and ratio < 0.95:
            add(out["underfed"], f"{grp}|{p}", 1)


# --- PO-73 の化学品（switches-on2-1221 と同じ数え方。ネオンの見直し #9583 の 2） ------------


class Chem:
    def __init__(self) -> None:
        self.out: dict[str, Any] = {
            "chem_idle_cells": {},  # 綿の作り方の繊維工場が化学品を持っていた施設×ターン
            "chem_idle_qty": {},
            "chem_idle_out": {},  # そのとき前のターンより手元が減った量
            "chem_idle_out_price": {},  # 減った量 × 化学品の値段の初めの値段に対する比 の和
            "chem_switch": {},  # 化学繊維から綿へ替えた回（手元に化学品があった回）
            "chem_switch_qty": {},
        }
        self.last: dict[tuple[int, int], tuple[int, bool]] = {}

    def island(self, island: Any, key: str, defs: Any, start: dict) -> None:
        out = self.out
        chem0 = start.get(CHEM) or 0
        ratio = (island.economy.prices.get(CHEM, 0) / chem0) if chem0 else 0.0
        for f in island.facilities:
            if f.kind != MILL or not f.built:
                continue
            recipe = defs.facilities[f.kind]["recipes"].get(f.recipe) or {}
            uses = CHEM in (recipe.get("inputs") or {})
            held = stock.total(f.stock, CHEM)
            prev = self.last.get((island.id, f.id))
            if not uses and held > 0:
                add(out["chem_idle_cells"], key, 1)
                add(out["chem_idle_qty"], key, held)
            if not uses and prev is not None and held < prev[0]:
                add(out["chem_idle_out"], key, prev[0] - held)
                add(out["chem_idle_out_price"], key, (prev[0] - held) * ratio)
            if prev is not None and prev[1] and not uses and prev[0] > 0:
                add(out["chem_switch"], key, 1)
                add(out["chem_switch_qty"], key, prev[0])
            self.last[(island.id, f.id)] = (held, uses)


# --- 切り替えが実際に効いた場面 ------------------------------------------------------------------


class Used:
    """15 個の切り替えが、それぞれ実際に効いた場面の数（切り替え → {数えた物: 数}）。読むだけ。

    切の腕でも同じように数える（切なら 0 のはず）。入の腕で 0 の物は「確かめられていない」。"""

    def __init__(self) -> None:
        self.n: dict[str, dict[str, float]] = {name: {} for name, _, _ in SWITCHES}
        self.sites: set[tuple[int, int]] = set()  # 引き込みつきで着工した工場（FM-84）
        # 家計の注文を組んでいる島の記録（MK-55・LB-49）
        self.offered: dict[str, int] | None = None
        self.mute = False  # food_unmet の中（「あれば買った量」の仮の注文）
        self.cap: tuple[int, int] | None = None
        self.cut = False
        self.caps: dict[str, int] = {}  # いま注文を組んだ層の食料の取り分
        # (層, 食料) → 飢えていない層の注文と、そのときの取り分（LB-49 の前の層の余りを含む）
        self.ordered: dict[tuple[str, str], tuple[int, int]] = {}

    def hit(self, switch: str, what: str, value: float = 1) -> None:
        if value:
            add(self.n[switch], what, value)

    def install(self) -> None:
        self._bloc()
        self._firms()
        self._food()
        self._others()

    def _bloc(self) -> None:
        me = self
        original_bidders = trade_mod._Round._bidders

        def bidders(round_, bloc, good):
            res = original_bidders(round_, bloc, good)
            if res and len(res) < len(bloc["members"]):
                me.hit(AVERAGE, "加盟国の一部だけで平均を出した圏×財×ターン")
            return res

        trade_mod._Round._bidders = bidders
        original_forget = blocs.forget_price

        def forget_price(bloc, good):
            if bloc["prices"].get(good):
                me.hit(AVERAGE, "圏の値段を消した圏×財×ターン")
            return original_forget(bloc, good)

        blocs.forget_price = forget_price
        original_reexport = traders.reexport_unsold

        def reexport_unsold(config, item, record, total, supply, members):
            before = item.get(traders.REEXPORT) or 0
            res = original_reexport(config, item, record, total, supply, members)
            waited = item.get(traders.NO_BUYERS, 0) >= config.get("trade.clearance_turns")
            if waited and total > before and item.get(traders.REEXPORT) == total:
                me.hit(REEXPORT, "手元の荷を全部輸出し直す荷に替えた商社×財×ターン")
            return res

        traders.reexport_unsold = reexport_unsold

    def _firms(self) -> None:
        me = self
        original_fill = firms_mod.EntryExit._fill

        def fill(recipe, shortages, demand, capacity, prices, cost, settings, spare=None):
            args = (recipe, shortages, demand, capacity, prices, cost, settings)
            res = original_fill(*args, spare)
            if spare and any(any(row) for g in recipe["outputs"] for row in spare.get(g, ())):
                plain = original_fill(*args, None)
                if res < plain:
                    me.hit(SPARE, "売れる見込みを下げた見積もり")
                    if res <= 0:
                        me.hit(SPARE, "うち参入の合図を消した見積もり")
            return res

        firms_mod.EntryExit._fill = staticmethod(fill)
        original_prime = founding._prime_inputs

        def prime_inputs(island, defs, config, turn=0):
            res = original_prime(island, defs, config, turn)
            if ((config.get(CARRY.rsplit(".", 1)[0]) or {}).get(CHEM) or 0) > 0:
                for f in island.facilities:
                    if CHEM in (fac.recipe_of(defs, f).get("inputs") or {}):
                        me.hit(CARRY, "化学品を持って始まった施設")
            return res

        founding._prime_inputs = prime_inputs

    def _food(self) -> None:
        me = self
        original_cap, original_unmet = mk.upgrade_cap, mk.food_unmet
        original_orders, original_cheaper = mk.food_orders, mk.cheaper_hungry_basket
        original_household = mk.Market._household_orders
        original_food = mk.Market._household_food

        def upgrade_cap(cheap, best, menu, budget):
            cap = original_cap(cheap, best, menu, budget)
            me.cap = (cap, sum(money_of(menu.unit[g], q) for g, q in best.items()))
            return cap

        def food_orders(need, caps, menu, food_budget, budget, within_budget=False):
            me.cap = None
            plan = original_orders(need, caps, menu, food_budget, budget, within_budget)
            if me.mute or me.offered is None:
                return plan
            # 売りに出ていない財の「あれば買った量」の仮の注文は数えない
            if any(q > 0 and me.offered.get(g, 0) <= 0 for g, q in caps.items()):
                return plan
            me.caps = caps
            if me.cap is not None:
                cap, whole = me.cap
                me.cut = me.cut or cap < min(food_budget, whole)
            return plan

        def food_unmet(*args, **kwargs):
            me.mute = True
            try:
                return original_unmet(*args, **kwargs)
            finally:
                me.mute = False

        def cheaper_hungry_basket(need, basket, shares, offered, menu, budget):
            res = original_cheaper(need, basket, shares, offered, menu, budget)
            if me.offered is not None and res != basket:
                me.cut = True
            return res

        def household_food(
            market, island, books, good, qty, limit, rate, tax, layer, priority, steps
        ):
            me.ordered[(layer, good)] = (qty, me.caps.get(good, 0))
            return original_food(
                market, island, books, good, qty, limit, rate, tax, layer, priority, steps
            )

        def household_orders(market, island, ctx, books, rate, offered):
            me.offered, me.cut, me.caps = offered, False, {}
            me.ordered.clear()
            res = original_household(market, island, ctx, books, rate, offered)
            me.offered = None
            if me.cut:
                me.hit(WITHIN, "お金に合わせて献立を安くした島×ターン")
            return res

        mk.upgrade_cap, mk.food_unmet = upgrade_cap, food_unmet
        mk.food_orders, mk.cheaper_hungry_basket = food_orders, cheaper_hungry_basket
        mk.Market._household_orders = household_orders
        mk.Market._household_food = household_food

    def _others(self) -> None:
        me = self
        original_place = orders.place

        def place(island, defs, config, f, turn):
            funded = orders.owner_funded(config, f) and bool(orders.yards(island, defs, config))
            want = orders.order_wanted(island, config, f, turn) if funded else 0
            qty = original_place(island, defs, config, f, turn)
            if funded and want > 0:
                me.hit(ORDERS, "全額を払えるかを見た注文")
                if qty < want:
                    me.hit(ORDERS, "うち隻数を減らしたか見送った注文")
            return qty

        orders.place = place

    def passed(self, island: Any, left: dict[str, int]) -> None:
        """飢えていない層が、前の層の余りの付いた取り分で、自分の人数の割合の分を超えて注文した
        食料があるか（LB-49）。計画経済の島は数えない（呼ばれない）。"""
        persons = {n: h["persons"] for n, h in island.economy.households.items()}
        total = sum(persons.values()) or 1
        for (layer, good), (qty, cap) in self.ordered.items():
            own = int(left.get(good, 0) * (persons.get(layer, 0) / total))
            if cap > own + 1 and qty > own + 1:
                self.hit(PASS, "前の層の余りを買った島×ターン")
                return

    def after(self, world: Any) -> None:
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            self.hit(
                AWAIT,
                "荷を待って取り壊しを延ばし始めた商社",
                int(s.get("firms.receiver_awaiting_cargo", 0) or 0),
            )
            if s.get("loans.pledge_food_kept"):
                self.hit(KEEP, "返済の前に食べ物の額を残した島×ターン")
            if s.get("power.owners_keep_food"):
                self.hit(OWNERS, "電気代の前に食べ物の額を残した島×ターン")
            if s.get("firms.closing_repaid"):
                self.hit(REPAY, "企業が閉める施設の借入を返した島×ターン")
            for k, v in s.items():
                if v and k.startswith("market.") and k.endswith(".food_unmet"):
                    self.hit(MK54, "取り分で止まった量を数えた島×食料×ターン")
            for entry in island.log:
                if entry.kind == "private_entry_small":
                    self.hit(SMALL, "小さく建てた工場")
                elif entry.kind == "private_growth":
                    self.hit(SMALL, "小さく建てた工場の建て増し")
                elif entry.kind == "evicted":
                    self.hit(EVICT, "補償つきの立ち退き")
            for f in island.facilities:
                if not f.built and fac.HOOKUP in f.ext and (island.id, f.id) not in self.sites:
                    self.sites.add((island.id, f.id))
                    self.hit(HOOKUP, "引き込みの送電線つきで着工した工場")


# --- 途中から入にするターンの後（ネオンの見直し #9741 の 1） ------------------------------------


class After:
    """途中から入の腕が 15 個を入にするターン start で切った数え。どの腕も同じターンで切る。読むだけ。

    全期間の合計では、入にする前の共通の期間で悪くなった分が薄まる（崩れは島×種類ごとに 1 回しか
    数えないので、前に当たった島で後から悪くなった分も見えない）。start が None なら何もしない。"""

    # 1 ターンずつ残す範囲: 入にする前の 12 ターンと、入にしてからの 24 ターン
    BEFORE, NEXT = 12, 24

    def __init__(self, start: int | None, bloc: Bloc, cargo: Cargo) -> None:
        self.start = start
        self.parts = {"bloc": bloc.out, "cargo": cargo.out}
        self.seen: set[tuple[int, str]] = set()
        self.last: dict[str, dict[str, float]] = {}
        self.out: dict[str, Any] = {
            "start": start,
            "hits": {},  # 崩れの種類 → start から後に当たった島の数（前に当たった島も数える）
            "hit_turns": {},  # 崩れの種類 → 当たった島×ターン
            "starved": {},  # "層|pre か post" → 飢えで亡くなった人
            "underfed": {},  # "層|pre か post" → 食べられた割合 0.95 未満の島×ターン
            "food_fac": 0,  # start から後の、市場・混合の島の食品工場の施設×ターン
            "win": [],  # start の前後の 1 ターンずつ
        }

    def install(self) -> None:
        me, out = self, self.out
        if self.start is None:
            return
        original = gate.Watch.hit

        def hit(watch, kind, turn, what="", since=None):
            again = kind in watch.hits and watch.hits[kind].last == turn
            original(watch, kind, turn, what, since)
            if turn >= me.start and not again:
                add(out["hit_turns"], kind, 1)
                if (id(watch), kind) not in me.seen:
                    me.seen.add((id(watch), kind))
                    add(out["hits"], kind, 1)

        gate.Watch.hit = hit

    def before(self) -> None:
        self.last = {
            name: {k: v for k, v in part.items() if isinstance(v, int | float)}
            for name, part in self.parts.items()
        }

    def after(self, world: Any, config: Any) -> None:
        if self.start is None:
            return
        out, t = self.out, world.turn
        seg = "post" if t >= self.start else "pre"
        row: dict[str, Any] = {"t": t, "starved": {}, "underfed": {}, "entries": {}, "log": {}}
        held = {"export": 0.0, "import": 0.0}
        for island in world.islands.values():
            if not island.has_economy:
                continue
            planned = island.regime.get("economy") == "planned"
            for k, v in island.stats.items():
                if not k.startswith("layer."):
                    continue
                _, layer, *what = k.split(".")
                if what == ["starved"] and v:
                    add(out["starved"], f"{layer}|{seg}", v)
                    add(row["starved"], layer, v)
                elif what == ["food"] and v < 0.95:
                    add(out["underfed"], f"{layer}|{seg}", 1)
                    add(row["underfed"], layer, 1)
            for f in island.facilities:
                if f.built and f.kind == "food_factory" and not planned and seg == "post":
                    out["food_fac"] += 1
            for f in traders_of(island, config):
                for good, item in traders.goods_of(f).items():
                    side = "export" if item.get("dir") == traders.EXPORT else "import"
                    held[side] += stock.total(f.stock, good) / 1000
            for entry in island.log:
                add(row["log"], entry.kind, 1)
                if entry.kind in ("private_entry", "private_entry_small"):
                    add(row["entries"], (entry.args or {}).get("facility", "?"), 1)
        if self.start - self.BEFORE <= t < self.start + self.NEXT:
            for name, part in self.parts.items():
                old = self.last.get(name, {})
                row[name] = {
                    k: round(v - old.get(k, 0), 3)
                    for k, v in part.items()
                    if isinstance(v, int | float) and v != old.get(k, 0)
                }
            row["held"] = {k: round(v, 1) for k, v in held.items()}
            out["win"].append(row)


# --- 本体 ---------------------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|on|mid|w354|w349 と --name が要る")
    flip_arg, rest = take(rest, "--flip")
    turns_arg, _ = take(rest, "--turns")
    half = int(turns_arg) // 2 if turns_arg else 0
    start = int(flip_arg) if flip_arg else FLIP.get(int(turns_arg or 0))
    flip = None
    if arm == "mid":
        flip = start
        if flip is None:
            raise SystemExit("mid は --turns 500 か 300 だけ（ほかのときは --flip が要る）")
    values = dict(ARMS[arm]) if flip is None else {}
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "base": {},  # 土台の切り替え → 読み込んだ値（BASE のとおりのはず）
        "switches": [list(x) for x in ARMS[arm]],
        "flip": flip,  # mid の腕で 15 個を入にしたターン
        "track": [],
        "turns": 0,
        "starved": 0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "log_kinds": {},  # ログの種類 → 数（島 × ターンの和）
        "imp_real": {},  # "grp|前半か後半" → 輸入の額 ÷ 物価指数 × 100 の和（見張り）
        "imp_cells": {},
        "fac_turns": {},  # "kind|grp|period" → 施設×ターン（建った物）
        "fac_rate": {},  # "kind|grp|period" → 稼働率の和
        "entries": {},  # "kind|grp|period" → 民営の参入（ログ private_entry）
        "entries_small": {},  # 同じく小さく建てた参入（FM-85。ログ private_entry_small）
        "base_used": {},  # 土台の MI-70 が使われた数
        "made": {},  # "good|grp|period" → 産出の和
        "price_end": {},  # good → 最後の値段 ÷ 初めの値段（計画経済でない島の中央値）
    }
    ref, ship, bloc, cargo, used = Unmet(mk), Ships(), Bloc(), Cargo(), Used()
    food, chem = Food(bool(values.get(MK54, False)), used), Chem()
    late = After(start, bloc, cargo)
    for part in (ref, ship, cargo, used, food, late):
        part.install()
    gdp_history: list[float] = []
    prices0: dict[int, dict] = {}
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        defs, config = game.defs, game.config
        for key, value in BASE:
            out["base"][key] = config.get(key)
            if config.get(key) is not value:
                raise SystemExit(f"土台の {key} が {value!r} でない（{config.get(key)!r}）")
        for key, value, _ in SWITCHES:
            if config.get(key) == value:
                raise SystemExit(f"{key} が初めから入（切の腕が切にならない）")
        if flip is None:
            for key, value in ARMS[arm]:
                set_switch(config.raw, key, value)
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        run = game.engine.run_turn

        def run_turn(world):
            if flip is not None and world.turn + 1 == flip:
                for key, value in ARMS[arm]:
                    set_switch(config.raw, key, value)
                food.signal = True
            ref.new_turn()
            food.new_turn()
            ship.before(world, config)
            bloc.before(world)
            late.before()
            report = run(world)
            ship.after(world, config)
            bloc.after(world, config)
            cargo.after(world, config)
            used.after(world)
            late.after(world, config)
            out["turns"] += 1
            t = world.turn
            p = period(t)
            gdp = pop = cpi_sum = 0.0
            died = out["starved"]
            n = 0
            ratios: dict[str, list[float]] = {}
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                key = f"{grp}|{p}"
                if island.id not in prices0:
                    prices0[island.id] = initial_prices(defs, config, island.resources)
                start = prices0[island.id]
                ref.island(island, key, start, food_goods)
                food.island(island, t, grp, food_goods)
                chem.island(island, key, defs, start)
                for entry in island.log:
                    add(out["log_kinds"], entry.kind, 1)
                    if entry.kind in ("private_entry", "private_entry_small"):
                        kind = (entry.args or {}).get("facility", "?")
                        small = entry.kind == "private_entry_small"
                        add(out["entries_small" if small else "entries"], f"{kind}|{key}", 1)
                for f in island.facilities:
                    if f.built:
                        add(out["fac_turns"], f"{f.kind}|{key}", 1)
                        add(out["fac_rate"], f"{f.kind}|{key}", f.operating_rate)
                        if f.recipe == ALU_AUTO:
                            add(out["base_used"], "MI-70 アルミ版の自動化の施設×ターン", 1)
                for k, v in s.items():
                    if k.startswith("production.") and v:
                        add(out["made"], f"{k.removeprefix('production.')}|{key}", v)
                if grp == "other":
                    for good, price in island.economy.prices.items():
                        if price and start.get(good):
                            ratios.setdefault(good, []).append(price / start[good])
                out["starved"] += int(s.get("population.starved", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                    seg = f"{grp}|{'late' if t > half else 'early'}"
                    add(out["imp_real"], seg, float(s.get("trade.imports", 0) or 0) * 100.0 / cpi)
                    add(out["imp_cells"], seg, 1)
                pop += sum(tile.population for tile in island.tiles)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            line = [round(gdp), round(out["cpi_mean"], 3), int(pop), out["starved"] - died]
            out["track"].append(line)
            out["price_end"] = {g: round(statistics.median(v), 4) for g, v in ratios.items() if v}
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out.update(ref.out)
    out.update(chem.out)
    out.update({"ships": ship.out, "bloc": bloc.out, "cargo": cargo.out, "food": food.out})
    out["used"], out["after"] = used.n, late.out
    with open(f"{name}.so3.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    shown = {k: out[k] for k in ("starved", "population")}
    print("simulate の戻り値", code, arm, json.dumps(shown))
    # 受付は 0 以外を落ちとみて出力を取らないので、出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".so3.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
