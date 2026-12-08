"""他国の造船所への船の前注文（FX-99。2026-12-08、本人のカード「他国の造船所に注文」。W-336）。

島に造船所のない海運業は、同じ貿易圏の他国の造船所に、島の中の前注文（FX-60。trade/orders.py）と同じ
形で船を注文します。

- 市場の段（orders.place）: 前の貿易の段で注文できる他国の造船所があった海運業は、注文したい隻数を
  ``economy[ABROAD_WANT]`` に書き、市場では船を買いません。造船所の島の市場の段（orders.run）は、
  他国の注文の分も作った船を取り置きます（払い・取り消し・引き渡しはしない）。
- 貿易の段（このファイル）: 着いた船を海運業の在庫に入れ（arrive。そのあと船団に入る）、為替の段で
  決済通貨を買い（fx_needs）、注文と手付け・建造の間の払い・引き渡しの残りを払い（settle）、作り
  上げて払い終えた船は造船所の島を出て、航海のターン数の後に着きます。
- 造船所は、届く見込みのターン（前の注文を作り終えてから全力で作る）と航海のターン数（道のりの区画 ÷
  ``trade.ship_speed``、切り上げ、最低 1）の合計が一番早い所。禁輸・戦争の相手の島は選びません。
- 値段は注文のときの造船所の島の輸送船の値段を、圏の決済通貨に直した額。代金は決済通貨で払います
  （決済通貨の島の海運業は自国通貨で）。払えない分は次のターンに持ち越します。
- 取り消しは FX-60 と同じ（届く見込みから ``trade.order_late_turns`` 過ぎても作り上がらなければ
  前払いを返す。買い手の倒産・消滅、作り上げたのに払われないなら返さない）。前払いは決済通貨で、造船所の
  持つ分から返し、足りない分は返りません。取り壊した造船所の注文も同じ（orders.cancel_all が島の
  ``ext[ABROAD_REFUNDS]`` に残し、ここで返す）。
- 帳簿: 造船所の島は船が出たときに売上と輸出、海運業の島は船が着いたときに仕入れと輸入に数えます
  （値打ちは払ったときのレートで直した額の合計）。国際収支は払ったときに財の取引に入れます。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from hakoniwa_core import ledger, stock
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import SEIZED, STATE_FACILITIES, Payer, books, entity_of, funds, payer_of
from hakoniwa_core.state import Facility, IslandState, LogEntry, WorldState
from hakoniwa_core.trade import blocs, cells, orders, policy, shipping_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.units import QUANTITY_SCALE, from_milli, money_of, round_money

MILLI = QUANTITY_SCALE
KIND = "ship_order_abroad"  # 仕訳と国際収支の種類: 他国の造船所への前注文の代金
REFUND_KIND = "ship_order_refund_abroad"  # 同じ: 前払いの返金


@dataclass
class Moves:
    """このターンの他国の注文で動いた額（貿易の段の島ごとの数に足す）。"""

    exports: dict[int, int] = field(default_factory=dict)  # 島 → 輸出（自国通貨）
    imports: dict[int, int] = field(default_factory=dict)  # 島 → 輸入（自国通貨）
    settled: list[tuple[int, int, int]] = field(default_factory=list)  # (島, 通貨, 額)


def enabled(config: GameConfig) -> bool:
    return bool(config.get("trade.order_abroad"))


def voyage(config: GameConfig, a: IslandState, b: IslandState) -> int:
    """島 a から b へ船が自分で航海するターン数。"""
    return max(1, math.ceil(cells(a, b) / max(1, config.get("trade.ship_speed"))))


@dataclass
class Choice:
    island: IslandState  # 造船所の島
    yard: Facility
    currency: int
    voyage: int


def candidates(
    world: WorldState, defs: Defs, config: GameConfig, island: IslandState, turn: int
) -> list[Choice]:
    """島 island の海運業が注文できる、同じ圏の他国の造船所（禁輸・戦争の相手は除く）。"""
    from hakoniwa_core.diplomacy import war

    good = config.get("trade.ship_good")
    enemies = set(war.enemies(world, island.id, turn))
    out: list[Choice] = []
    seen: set[int] = set()
    for bloc in blocs.member_of(world, island.id):
        for m in sorted(bloc["members"]):
            other = world.islands.get(m)
            if m == island.id or m in seen or other is None or not other.has_economy:
                continue
            if m in enemies or policy.blocked(world, island.id, m, good):
                continue
            seen.add(m)
            days = voyage(config, other, island)
            for yard in orders.yards(other, defs, config):
                out.append(Choice(other, yard, bloc["currency"], days))
    return out


def _best(defs: Defs, config: GameConfig, choices: list[Choice], qty: int, turn: int) -> Choice:
    return min(
        choices,
        key=lambda c: (
            orders._due_turn(defs, config, c.yard, qty, turn) + c.voyage,
            c.island.id,
            c.yard.id,
        ),
    )


def _price(world: WorldState, config: GameConfig, choice: Choice) -> int:
    """1 隻の値段（決済通貨）。"""
    price = choice.island.economy.prices.get(config.get("trade.ship_good"), 0)
    if choice.island.id == choice.currency:
        return price
    fxrates.ensure(world, choice.island, choice.currency)
    return fxrates.to_foreign(choice.island, choice.currency, price)


def _can_pay(island: IslandState, payer: Payer, currency: int) -> int:
    if island.id == currency:
        return funds.available(island, payer)
    return fxmoney.holding(island, payer.entity, currency)


def _buyer_payer(o: dict[str, Any]) -> Payer:
    return Payer(o["payer"], o.get("item") or None)


def _yard_payer(config: GameConfig, yard: Facility) -> Payer:
    entity = entity_of(config, yard)
    return Payer(entity, STATE_FACILITIES if entity == ledger.GOV else None)


def _pay(
    world: WorldState,
    o: dict[str, Any],
    due: int,
    yard_island: IslandState,
    yard_entity: str,
    moves: Moves,
) -> None:
    """注文 o の払うべき額 due（決済通貨）まで、買い手が払える分を払う。"""
    owed = due - o["paid"]
    buyer_island = world.islands.get(o["island"])
    if owed <= 0 or buyer_island is None:
        return
    payer = _buyer_payer(o)
    currency = o["currency"]
    owed = min(owed, _can_pay(buyer_island, payer, currency))
    if owed <= 0:
        return
    value = owed if yard_island.id == currency else fxrates.to_own(yard_island, currency, owed)
    cost = fxmoney.transfer(
        world,
        currency,
        (buyer_island.id, payer.entity),
        (yard_island.id, yard_entity),
        owed,
        KIND,
        value,
        payer=payer if buyer_island.id == currency else None,
    )
    o["paid"] += owed
    o["value"] = o.get("value", 0) + value
    o["cost"] = o.get("cost", 0) + cost
    moves.settled += [(buyer_island.id, currency, owed), (yard_island.id, currency, owed)]


def _refund(
    world: WorldState,
    config: GameConfig,
    yard_island: IslandState,
    yard_entity: str,
    yard_payer: Payer,
    o: dict[str, Any],
    moves: Moves,
) -> None:
    """前払いを決済通貨で、造船所の持つ分から返す（足りない分は返らない）。"""
    buyer_island = world.islands.get(o["island"])
    currency = o["currency"]
    if buyer_island is None or o["paid"] <= 0:
        return
    have = (
        funds.available(yard_island, yard_payer)
        if yard_island.id == currency
        else fxmoney.holding(yard_island, yard_entity, currency)
    )
    amount = min(o["paid"], max(0, have))
    if amount <= 0:
        return
    value = (
        amount if buyer_island.id == currency else fxrates.to_own(buyer_island, currency, amount)
    )
    fxmoney.transfer(
        world,
        currency,
        (yard_island.id, yard_entity),
        (buyer_island.id, o["payer"]),
        amount,
        REFUND_KIND,
        value,
        payer=yard_payer if yard_island.id == currency else None,
    )
    moves.settled += [(buyer_island.id, currency, amount), (yard_island.id, currency, amount)]


def _forget(world: WorldState, config: GameConfig, o: dict[str, Any]) -> None:
    """買い手の、他国に注文して着いていない船の数から o を除く。"""
    buyer = _buyer(world, o)
    if buyer is None:
        return
    left = buyer.economy.get(orders.ABROAD, 0) - o["qty"]
    if left > 0:
        buyer.economy[orders.ABROAD] = left
    else:
        buyer.economy.pop(orders.ABROAD, None)


def _buyer(world: WorldState, o: dict[str, Any]) -> Facility | None:
    island = world.islands.get(o["island"])
    return None if island is None else island.facility(o["buyer"])


def _drop(yard: Facility, o: dict[str, Any]) -> None:
    yard.economy[orders.ORDERS] = [x for x in orders.orders_of(yard) if x is not o]
    if not yard.economy[orders.ORDERS]:
        yard.economy.pop(orders.ORDERS)


def _cancel(
    world: WorldState,
    config: GameConfig,
    yard_island: IslandState,
    yard: Facility,
    o: dict[str, Any],
    refund: bool,
    moves: Moves,
) -> None:
    _drop(yard, o)
    if refund:
        _refund(
            world, config, yard_island, entity_of(config, yard), _yard_payer(config, yard), o, moves
        )
    _forget(world, config, o)
    args = {"count": from_milli(o["qty"]), "x": yard.x, "y": yard.y, "island": yard_island.name}
    kind = "ship_order_abroad_cancelled" if refund else "ship_order_abroad_defaulted"
    yard_island.log.append(LogEntry(kind, args))
    buyer_island = world.islands.get(o["island"])
    if buyer_island is not None:
        buyer_island.log.append(LogEntry(kind, args))


def _depart(
    world: WorldState,
    config: GameConfig,
    turn: int,
    yard_island: IslandState,
    yard: Facility,
    o: dict[str, Any],
    moves: Moves,
) -> None:
    """作り上げて払い終えた注文の船を、造船所の島から出す（造船所の売上と島の輸出に数える）。"""
    good = config.get("trade.ship_good")
    _drop(yard, o)
    buyer_island = world.islands.get(o["island"])
    buyer = _buyer(world, o)
    qty = o["qty"]
    batches = stock.take_batches(yard.stock, good, qty, None)
    value = o.get("value", 0)
    books.stock_moved(yard_island, yard.id, good, -qty)
    books.add(yard_island, yard.id, books.SALES, value)
    books.add_trade(yard_island, "exports", good, value)
    if buyer_island is not None:
        books.add_partner_trade(
            yard_island, str(buyer_island.id), "exports", good, value, route=books.ROUTE_CONTRACT
        )
    moves.exports[yard_island.id] = moves.exports.get(yard_island.id, 0) + value
    args = {"count": from_milli(qty), "x": yard.x, "y": yard.y, "turns": o["voyage"]}
    yard_island.log.append(LogEntry("ship_order_abroad_departed", args))
    if buyer is None:  # 念のため（取り消しの後に来ないはず）
        return
    buyer.economy.setdefault(orders.INBOUND, []).append(
        {
            "arrive": turn + o["voyage"],
            "qty": qty,
            "batches": batches,
            "cost": o.get("cost", 0),
            "from": yard_island.id,
        }
    )
    # 届く船で様子が変わるので、船が足りなかった記録は数え直す（FX-60 の引き渡しと同じ）
    buyer.economy.pop("ships_short", None)
    buyer.economy.pop(orders.SHORT_LOAD, None)


def arrive(world: WorldState, config: GameConfig, turn: int, ids: list[int], moves: Moves) -> None:
    """航海を終えた注文の船を海運業の在庫に入れる（仕入れと島の輸入に数える。そのあと船団に入る）。"""
    good = config.get("trade.ship_good")
    for i in ids:
        island = world.islands[i]
        f = shipping_of(island, config)
        if f is None or not f.economy.get(orders.INBOUND):
            continue
        keep = []
        for ship in f.economy[orders.INBOUND]:
            if ship["arrive"] > turn:
                keep.append(ship)
                continue
            qty, cost = ship["qty"], ship["cost"]
            stock.put_batches(f.stock, good, ship["batches"])
            books.stock_moved(island, f.id, good, qty)
            books.add(island, f.id, books.PURCHASES, cost)
            books.add_trade(island, "imports", good, cost)
            books.add_partner_trade(
                island, str(ship["from"]), "imports", good, cost, route=books.ROUTE_CONTRACT
            )
            moves.imports[i] = moves.imports.get(i, 0) + cost
            left = f.economy.get(orders.ABROAD, 0) - qty
            if left > 0:
                f.economy[orders.ABROAD] = left
            else:
                f.economy.pop(orders.ABROAD, None)
            other = world.islands.get(ship["from"])
            args = {"count": from_milli(qty), "island": other.name if other else ""}
            island.log.append(LogEntry("ship_order_abroad_arrived", args))
        if keep:
            f.economy[orders.INBOUND] = keep
        else:
            f.economy.pop(orders.INBOUND)


def _orders_by_buyer(world: WorldState) -> dict[tuple[int, int], list[dict[str, Any]]]:
    out: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for island in world.islands.values():
        for yard in island.facilities:
            for o in orders.orders_of(yard):
                if orders.foreign(o):
                    out.setdefault((o["island"], o["buyer"]), []).append(o)
    return out


def fx_needs(
    world: WorldState, defs: Defs, config: GameConfig, island: IslandState, turn: int
) -> tuple[str, Payer, dict[int, int]] | None:
    """為替の段で海運業が買う決済通貨（このターンの他国の注文の支払いと、新しい注文の手付け）。
    (主体, 払い手, 通貨 → 額)。決済通貨の島の海運業や、要る物のない海運業は None。"""
    if not enabled(config):
        return None
    f = shipping_of(island, config)
    if f is None:
        return None
    payer = payer_of(defs, config, f)
    need: dict[int, int] = {}
    for o in _orders_by_buyer(world).get((island.id, f.id), []):
        due = (
            orders._value(o) if o["built"] >= o["qty"] else orders._scheduled(config, o, o["built"])
        )
        if due > o["paid"]:
            need[o["currency"]] = need.get(o["currency"], 0) + due - o["paid"]
    want = f.economy.get(orders.ABROAD_WANT, 0)
    if want > 0:
        choices = candidates(world, defs, config, island, turn)
        if choices:
            choice = _best(defs, config, choices, want, turn)
            price = _price(world, config, choice)
            deposit = round_money(money_of(price, want) * config.get("trade.order_deposit"))
            need[choice.currency] = need.get(choice.currency, 0) + deposit
    need = {c: a for c, a in need.items() if c != island.id and a > 0}
    return (payer.entity, payer, need) if need else None


def settle(
    world: WorldState, defs: Defs, config: GameConfig, turn: int, ids: list[int], moves: Moves
) -> None:
    """取り壊した造船所の返金、注文の取り消し・払い・出港、新しい注文と手付け、次のターンの見込み。"""
    if not enabled(config):
        return
    late = config.get("trade.order_late_turns")
    shipping_kind = config.get("trade.shipping_facility")
    for i in ids:
        island = world.islands[i]
        for o in island.economy.ext.pop(orders.ABROAD_REFUNDS, []):
            entity = o.pop("yard_entity")
            payer = Payer(entity, STATE_FACILITIES if entity == ledger.GOV else None)
            _refund(world, config, island, entity, payer, o, moves)
            _forget(world, config, o)
    for i in ids:
        yard_island = world.islands[i]
        for yard in sorted(yard_island.facilities, key=lambda f: f.id):
            if not any(orders.foreign(o) for o in orders.orders_of(yard)):
                continue
            entity = entity_of(config, yard)
            for o in list(orders.orders_of(yard)):
                if not orders.foreign(o):
                    continue
                buyer = _buyer(world, o)
                if buyer is None or SEIZED in buyer.economy or buyer.kind != shipping_kind:
                    _cancel(world, config, yard_island, yard, o, False, moves)
                elif o["built"] < o["qty"] and turn > o["due"] + late:
                    _cancel(world, config, yard_island, yard, o, True, moves)
                elif turn > o["due"] + late:
                    _cancel(world, config, yard_island, yard, o, False, moves)
                elif o["built"] < o["qty"]:
                    _pay(
                        world,
                        o,
                        orders._scheduled(config, o, o["built"]),
                        yard_island,
                        entity,
                        moves,
                    )
                else:
                    _pay(world, o, orders._value(o), yard_island, entity, moves)
                    # 作りかけ（MK-52）が在庫に仕上がるまでは出さない
                    ready = stock.total(yard.stock, config.get("trade.ship_good")) >= o["qty"]
                    if o["paid"] >= orders._value(o) and ready:
                        _depart(world, config, turn, yard_island, yard, o, moves)
    shippings = []
    for i in ids:
        island = world.islands[i]
        f = shipping_of(island, config)
        if f is None:
            continue
        shippings.append((island, f))
        choices = candidates(world, defs, config, island, turn)
        if choices:
            f.economy[orders.ABROAD_OK] = True
        else:
            f.economy.pop(orders.ABROAD_OK, None)
        want = f.economy.pop(orders.ABROAD_WANT, 0)
        if want > 0 and choices and SEIZED not in f.economy:
            _place(world, defs, config, turn, island, f, want, choices, moves)
    dues = _next_dues(world, defs, config)
    for island, f in shippings:
        _next_due(world, island, f, dues.get((island.id, f.id), {}))


def _next_dues(
    world: WorldState, defs: Defs, config: GameConfig
) -> dict[tuple[int, int], dict[int, int]]:
    """(買い手の島, 海運業) → 決済通貨 → 次のターンの他国の注文の支払いの見込み（造船所が全力で
    作ったとき。今の払い残しを含む）。"""
    out: dict[tuple[int, int], dict[int, int]] = {}
    for island in world.islands.values():
        for yard in island.facilities:
            if not any(orders.foreign(o) for o in orders.orders_of(yard)):
                continue
            for o, left in orders.next_dues(defs, config, yard):
                if orders.foreign(o) and left > 0:
                    mine = out.setdefault((o["island"], o["buyer"]), {})
                    mine[o["currency"]] = mine.get(o["currency"], 0) + left
    return out


def _place(
    world: WorldState,
    defs: Defs,
    config: GameConfig,
    turn: int,
    island: IslandState,
    f: Facility,
    want: int,
    choices: list[Choice],
    moves: Moves,
) -> None:
    """海運業 f が他国の造船所に want 隻を注文し、手付けを払う（払える隻数まで）。"""
    choice = _best(defs, config, choices, want, turn)
    price = _price(world, config, choice)
    if price <= 0:
        return
    payer = payer_of(defs, config, f)
    per_ship = round_money(money_of(price, MILLI) * config.get("trade.order_deposit"))
    qty = want
    if per_ship > 0:
        qty = min(want, _can_pay(island, payer, choice.currency) // per_ship * MILLI)
    if qty <= 0:
        return
    yard = choice.yard
    order = {
        "buyer": f.id,
        "island": island.id,
        "payer": payer.entity,
        "item": payer.item or "",
        "currency": choice.currency,
        "qty": qty,
        "built": 0,
        "price": price,
        "paid": 0,
        "value": 0,
        "cost": 0,
        "placed": turn,
        "due": orders._due_turn(defs, config, yard, qty, turn),
        "voyage": choice.voyage,
    }
    yard.economy.setdefault(orders.ORDERS, []).append(order)
    _pay(
        world,
        order,
        orders._scheduled(config, order, 0),
        choice.island,
        entity_of(config, yard),
        moves,
    )
    f.economy[orders.ABROAD] = f.economy.get(orders.ABROAD, 0) + qty
    turns = order["due"] - turn + choice.voyage
    args = {"count": from_milli(qty), "island": choice.island.name, "turns": turns}
    island.log.append(LogEntry("ship_order_abroad_placed", args))
    args = {"count": from_milli(qty), "x": yard.x, "y": yard.y, "island": island.name}
    choice.island.log.append(LogEntry("ship_order_abroad_received", args))


def _next_due(world: WorldState, island: IslandState, f: Facility, dues: dict[int, int]) -> None:
    """次のターンの他国の注文の支払いの見込みを自国通貨に直して残す。海運業の次の支払いの見込み
    （economy/start.py）に足して、運転資金で決済通貨を買えるようにする。"""
    total = 0
    for currency, left in sorted(dues.items()):
        if currency != island.id:
            fxrates.ensure(world, island, currency)
            left = fxrates.to_own(island, currency, left)
        total += left
    if total > 0:
        f.economy[orders.ABROAD_DUE] = total
    else:
        f.economy.pop(orders.ABROAD_DUE, None)
