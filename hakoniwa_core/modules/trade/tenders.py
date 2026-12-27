"""貿易の段での入札の申し送り、落札、罰金の支払い（W-268、FX-71・FX-72）。"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.diplomacy import is_inactive
from hakoniwa_core.economy import Payer, funds
from hakoniwa_core.military import naval
from hakoniwa_core.orders import fail_deferred
from hakoniwa_core.registry import OrderFailed
from hakoniwa_core.state import IslandState, LogEntry, WorldState
from hakoniwa_core.trade import (
    KEY,
    contracts,
    currency_label,
    island_state,
    lighters,
    policy,
    port_of,
    tenders,
    tradable,
    traders,
    unit_weight,
)
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import to_milli


def is_withdrawal(req: dict[str, Any]) -> bool:
    """入札自体の取り下げと値段を省いた札は、ほかの申し送りの前に処理する。"""
    return req["kind"] == "cancel_tender" or (
        req["kind"] == "bid_tender" and req.get("price") is None
    )


class TenderRound:
    def __init__(
        self,
        world: WorldState,
        defs: Defs,
        config: GameConfig,
        turn: int,
        ready: Collection[int],
        out: Collection[int],
        ctx: StageContext,
    ) -> None:
        self.world = world
        self.defs = defs
        self.config = config
        self.turn = turn
        self.ready = ready
        self.out = out  # 計算し直しで貿易から外した国（GT-54）
        self.ctx = ctx
        self.cancel_by: dict[int, set[int]] = {}
        self.ends_before: dict[int, int | None] = {}

    def before_requests(self, taken: dict[int, list[tuple[dict[str, Any], int | None]]]) -> None:
        # やめる罰金は、命令を処理する前の終わりと比べて決める（FX-01）。
        self.ends_before = {
            c["id"]: c["end"]
            for c in contracts.contracts(self.world)
            if c.get("tender")
            and c["state"] == contracts.ACTIVE
            and c.get("cancelled_by") is None
            and c.get("terminated_by") is None
        }
        for i, requests in taken.items():
            for req, order_id in self.ctx.each_request(i, requests):
                if is_withdrawal(req):
                    self.request(self.world.islands[i], req, order_id)

    def request(self, island: IslandState, req: dict[str, Any], order_id: int | None) -> None:
        reason = self._request(island, req) if island.id in self.ready else "reason_trade_not_ready"
        if reason is not None:
            fail_deferred(island, order_id, reason)
            island.log.append(
                LogEntry("tender_request_failed", {"order": req["kind"], "reason": reason})
            )

    def _request(self, island: IslandState, req: dict[str, Any]) -> str | None:
        kind = req["kind"]
        if kind == "settle_tender_default":
            c = contracts.find(self.world, req["contract"])
            if c is None:
                return "reason_contract_unknown"
            return tenders.settle(self.world, island, c, req["choice"], self.turn)
        if kind == "open_tender":
            good = req["good"]
            if not tradable(self.defs, good):
                return "reason_not_tradable"
            if req["deadline"] > self.config.get("trade.tender.max_open_turns"):
                return "reason_tender_deadline"
            reason = self._entry(island, good)
            if reason is None:
                tenders.open_tender(self.world, island, req, self.turn)
            return reason
        t = tenders.find(self.world, req["tender"])
        if t is None:
            return "reason_tender_unknown"
        if kind == "cancel_tender":
            return tenders.withdraw(self.world, island, t, self.turn)
        if req["good"] != t["good"]:
            return "reason_tender_good"
        price = req.get("price")
        if price is not None:
            reason = self._entry(island, t["good"])
            if reason is not None:
                return reason
            if not tenders.floor_price(self.config, t["cap"]) <= price <= t["cap"]:
                return "reason_tender_price"
        return tenders.bid(self.world, island, t, price)

    def _entry(self, island: IslandState, good: str) -> str | None:
        if tenders.barred(self.world, island.id):
            return "reason_tender_barred"
        if (
            unit_weight(self.defs, good) > 0
            and port_of(island, self.config) is None
            and not lighters(island, self.config)
        ):
            return "reason_tender_port"
        return None

    def note_cancel(self, contract: dict[str, Any], island_id: int) -> None:
        if contract["id"] in self.ends_before:
            self.cancel_by.setdefault(contract["id"], set()).add(island_id)

    def finish_requests(self, cancel_wait: int) -> None:
        # 両国がやめたときは合意とし、終わりが早まる一方の解約だけに罰金を残す。
        for contract_id, by in sorted(self.cancel_by.items()):
            end = self.ends_before[contract_id]
            if len(by) == 1 and (end is None or self.turn + 1 + cancel_wait < end):
                c = contracts.find(self.world, contract_id)
                if c is not None:
                    tenders.cancel_claim(self.world, self.config, c, next(iter(by)), self.turn)
        self._award()
        tenders.lapse_claims(self.world, self.turn)

    def _award(self) -> None:
        """締め切りの入札は、全島の命令が済んでから有効な札の中で一番安い国に落とす。"""
        offers = self.world.ext.get(KEY, {}).get("tenders", ())
        for t in sorted(offers, key=lambda t: t["id"]):
            if t["state"] != tenders.OPEN or t["deadline"] > self.turn:
                continue
            if t["buyer"] in self.out:
                continue  # 入札を開いた国を外した月は、落とすのを次の月へ延ばす
            buyer, good = t["buyer"], t["good"]
            winner = None
            if self._eligible(buyer, good):
                winner = next(
                    (
                        bidder
                        for bidder in tenders.ranked(self.world, t, self.turn)
                        if self._eligible(bidder, good)
                        and not policy.blocked(self.world, bidder, buyer, good)
                    ),
                    None,
                )
            tenders.award(self.world, t, winner, self.turn)

    def _eligible(self, island_id: int, good: str) -> bool:
        island = self.world.islands.get(island_id)
        return (
            island is not None
            and island_id in self.ready
            and not is_inactive(island)
            and self._entry(island, good) is None
        )

    def blockade_by(self, contract: dict[str, Any]) -> int | None:
        buyer, seller = contract["buyer"], contract["seller"]
        owners = naval.blocking_owners(
            self.world, self.defs, self.config, self.turn, buyer, seller, contract["good"]
        )
        # 当事者と第三国の封鎖の両方で止まるときは、第三国のわけが先（FX-72）。
        return min(owners, key=lambda owner: owner in (buyer, seller), default=None)

    def record_embargo(self, contract: dict[str, Any]) -> None:
        tenders.record_embargo(self.world, self.config, contract, self.turn)

    def record_short(
        self,
        contract: dict[str, Any],
        want: int,
        limits: dict[str, int],
        blockade_by: int | None,
        by_seller: bool = False,
    ) -> None:
        """by_seller は、売り手が船を手配する契約か（船と運賃の足りないのが売り手のわけになる。
        SH-02）。"""
        tenders.record_short(
            self.world,
            self.config,
            contract,
            tenders.split_short(want, limits, by_seller),
            self.turn,
            blockade_by=blockade_by,
            by_seller=by_seller,
        )

    def pay_penalties(self) -> None:
        """取ると決まった罰金を契約の履行前に払い、払えない分は未払いにする（FX-72）。"""
        state = self.world.ext.get(KEY, {})
        debts = state.get("tender_debts", ())
        if not debts:
            return
        keep = []
        payer_funds = Payer(ledger.GOV, traders.CONTRACT_SUPPLY)
        for d in sorted(debts, key=lambda d: d["id"]):
            payer = self.world.islands.get(d["payer"])
            payee = self.world.islands.get(d["payee"])
            if (
                d["due"] > self.turn
                or payer is None
                or payee is None
                or payer.id not in self.ready
                or payee.id in self.out
                or is_inactive(payer)
            ):
                keep.append(d)
                continue
            amount = min(d["amount"], funds.available(payer, payer_funds))
            if amount > 0:
                # お金の援助と同じ道で、払う国の通貨を受ける国が外貨として受け取る。
                fxrates.ensure(self.world, payee, payer.id)
                received = fxrates.to_own(payee, payer.id, amount)
                fxmoney.transfer(
                    self.world,
                    payer.id,
                    (payer.id, ledger.GOV),
                    (payee.id, ledger.GOV),
                    amount,
                    tenders.PENALTY,
                    received,
                    payer=payer_funds,
                    values={payer.id: amount, payee.id: received},
                )
                d["amount"] -= amount
            args = {
                "contract": d["contract"],
                "payer": payer.name,
                "payee": payee.name,
                "amount": amount,
                "left": d["amount"],
                "currency": currency_label(self.world, payer.id),
            }
            kind = "tender_penalty_paid" if d["amount"] <= 0 else "tender_penalty_unpaid"
            payer.log.append(LogEntry(kind, args))
            payee.log.append(LogEntry(kind, args))
            if d["amount"] > 0:
                d["late"] = True
                keep.append(d)
        state["tender_debts"] = keep

    def close(self) -> None:
        tenders.close(self.world, self.turn)
        # 外した国の分も決める（この月に決まった、次の月に払う罰金の取り置きが抜けないように）
        for i in [*self.ready, *sorted(self.out)]:
            state = island_state(self.world.islands[i])
            due = tenders.due_of(self.world, i, self.turn + 1)
            if due:
                state[tenders.DUE] = due
            else:
                state.pop(tenders.DUE, None)


def _check_economy(island: IslandState) -> None:
    if not island.has_economy:
        raise OrderFailed("reason_no_economy")


def check_open_tender(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    """締め切りの上限と港・未払いは貿易の段で見る。"""
    _check_economy(island)
    good = payload.get("good")
    if not isinstance(good, str) or not tradable(defs, good):
        raise OrderFailed("reason_not_tradable")
    for key in ("turns", "cap", "deadline"):
        if not isinstance(payload.get(key), int) or payload[key] <= 0:
            raise OrderFailed("reason_invalid_payload")
    try:
        quantity = to_milli(payload.get("quantity", 0))
    except (OverflowError, ValueError) as exc:
        raise OrderFailed("reason_invalid_payload") from exc
    if quantity <= 0:
        raise OrderFailed("reason_invalid_payload")
    delivery = payload.get("delivery")
    if delivery is not None and delivery not in contracts.DELIVERIES:
        raise OrderFailed("reason_invalid_payload")
    if payload.get("carriage") not in (None, *contracts.CARRIAGES):
        raise OrderFailed("reason_invalid_payload")


def check_tender_ref(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    _check_economy(island)
    if not isinstance(payload.get("tender"), int):
        raise OrderFailed("reason_invalid_payload")


def check_bid_tender(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    """値段を省くと取り下げ。値段の幅と品目は貿易の段で入札と比べる。"""
    check_tender_ref(island, payload, defs)
    if not isinstance(payload.get("good"), str):
        raise OrderFailed("reason_invalid_payload")
    price = payload.get("price")
    if price is not None and (not isinstance(price, int) or price <= 0):
        raise OrderFailed("reason_invalid_payload")


def check_settle_tender(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    _check_economy(island)
    if not isinstance(payload.get("contract"), int) or payload.get("choice") not in tenders.CHOICES:
        raise OrderFailed("reason_invalid_payload")


ORDERS = {
    "open_tender": check_open_tender,
    "bid_tender": check_bid_tender,
    "cancel_tender": check_tender_ref,
    "settle_tender_default": check_settle_tender,
}
