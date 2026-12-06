"""株式市場の段（stocks。設計書 16 株式市場。段 1 の 1b: 上場と、月 1 回の株の売り買いの土台）。

全島の段で、集める（collect）→ 一度に決める（resolve）→ 各島に返す（apply）の形にします（タブ 1
OV-09）。段 1 では島ごとに閉じていますが、段 3 で外国の注文が同じ板に並ぶので、初めからこの形です。
置き場所は ``firms_funds``（配当）の後、``entry_exit``（参入）の前。その月の決算と配当が済んでから
売り買いし、集まったお金を同じ月の参入が使います。

- 切り替え ``stocks.enabled`` が切なら、何もしません（SM-25）。
- 取引所が動いていない月（建っていない・人手がない・閉鎖の途中・計画経済）は、上場も売り買いもなく、
  値段は前の月のままです（SM-05）。
- 上場（SM-06・07）: 条件を満たす企業のうち、お金が要る企業（出資を集める順の 1d が印を付ける）と、
  株主の資本家階級の預金が暮らしの分を割ったときの企業が、1 か月に
  ``stocks.listings_per_turn`` 社まで上場します。今の株主が持ち株の ``stocks.ipo_float`` を
  売り出し、初めの値段の基準は値踏み、値幅は初回だけ ``stocks.ipo_band``。1 株の値踏みが額面より
  大きければ、先に株を等しく分けます。
- 売り買い（SM-09・10）: 銘柄ごとに月 1 回の板寄せ（market/auction.py）。基準の値段は前の月の値段、
  約定しなければ気配を次の基準にします。代金は預金で動き、買い手と売り手が手数料を取引所に払います。
  注文は ``SOURCES`` に足した関数が作ります（1b は上場の売り出しだけ。家計の注文は 1c が足す）。
  買い注文は払える分だけを出す決まりで、払えない約定は作りません（念のため、払える株数までに切る）。
- 上場をやめる（SM-08）: 建った施設がなくなった・債務超過が ``stocks.delist_turns`` 続いた。
  その月の売り買いの前に外します。株と株主は残ります。国有化と企業が消えたときは、企業の記録ごとなくなります。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from hakoniwa_core.economy import OWNERS, Payer, funds, household, shares, stocks
from hakoniwa_core.economy import companies as co
from hakoniwa_core.market import auction
from hakoniwa_core.registry import Registry, WorldStage
from hakoniwa_core.state import OWNER_PRIVATE, Facility, IslandState, LogEntry
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, part, to_basis


@dataclass(frozen=True)
class Quote:
    """株の注文。limit が None の注文は指値なし（買いは値幅の上端、売りは下端まで受ける）。"""

    holder: str
    quantity: int
    limit: int | None = None
    priority: int = 0


@dataclass
class Book:
    """1 つの銘柄のこの月の板。"""

    number: int
    reference: int  # 基準の値段（前の月の値段。上場の月は値踏み）
    width: int  # 値幅（1 万分の 1）
    buys: list[Quote] = field(default_factory=list)
    sells: list[Quote] = field(default_factory=list)
    listing: bool = False  # この月に上場する
    times: int = 1  # 上場の前に株を分ける倍率（株式分割）


@dataclass
class Plan:
    """島のこの月の注文（collect の結果）。"""

    open: bool
    books: dict[int, Book] = field(default_factory=dict)


@dataclass
class Outcome:
    """1 つの銘柄の板寄せの結果。"""

    price: int  # 約定の値段（約定がなければ気配。注文が片側だけなら基準の値段）
    volume: int
    demand: int
    supply: int
    fills: list[tuple[str, str, int]] = field(default_factory=list)  # (買い手, 売り手, 株数)


# 注文を作る関数（島・段の文脈・この月の板）。板の buys・sells に注文を足す。島の状態は書き換えない
Source = Callable[[IslandState, StageContext, dict[int, Book]], None]
SOURCES: list[Source] = []


def pick_listings(island: IslandState, ctx: StageContext) -> list[int]:
    """この月に上場する企業（SM-06）: 条件を満たし、お金が要る印のある企業（番号の順）と、株主の
    資本家階級の預金が暮らしの分を割っているときの、資本家階級が株を持つ企業（純資産の大きい順）。"""
    from hakoniwa_core.economy.households import owners_spare

    config = ctx.config
    limit = config.get("stocks.listings_per_turn")
    found = stocks.candidates(island, config, ctx.turn)
    if not found or limit <= 0:
        return []
    picked = sorted(n for n in found if stocks.WANTS in (co.record(island, n) or {}))
    name = household(OWNERS)
    if OWNERS in island.economy.households and owners_spare(island, ctx.defs, config) <= 0:
        for number in found:
            rec = co.record(island, number)
            if number not in picked and rec is not None and shares.held(rec, name) > 0:
                picked.append(number)
    worths = co.net_worths(island)
    ready = [n for n in picked if _can_pay_listing(island, ctx, n, worths.get(n, 0))]
    return ready[:limit]


def _can_pay_listing(island: IslandState, ctx: StageContext, number: int, worth: int) -> bool:
    """上場の料金を今の預金で払える企業か（払えない企業は上場しない。料金を払わずに上場させない）。"""
    book = listing_book(island, ctx, number, worth)
    rec = co.record(island, number)
    assert rec is not None
    fee = stocks.listing_fee(ctx.config, book.reference * shares.issued(rec) * book.times)
    return stocks.can_pay(island, co.entity(number), fee)


def listing_book(island: IslandState, ctx: StageContext, number: int, worth: int) -> Book:
    """上場する企業の初めの板: 基準の値段は値踏み（SM-12）、値幅は stocks.ipo_band、今の株主が
    持ち株の stocks.ipo_float を指値なしで売り出す（SM-07）。1 株の値踏みが額面より大きければ、
    先に株を等しく分ける倍率も決める。"""
    config = ctx.config
    rec = co.record(island, number)
    assert rec is not None
    par = config.get("stocks.par")
    value = stocks.fair_value(island, config, number, stocks.base_premium(config), worth)
    times = -(-value // par) if value > par else 1
    reference = max(1, value // times)
    book = Book(number, reference, to_basis(config.get("stocks.ipo_band")), listing=True)
    book.times = times
    share = to_basis(config.get("stocks.ipo_float"))
    for holder, count in sorted(shares.register(rec).items()):
        offered = part(count * times, share)
        if offered > 0:
            book.sells.append(Quote(holder, offered))
    return book


def make_plan(island: IslandState, ctx: StageContext) -> Plan | None:
    """島のこの月の板（島の状態は書き換えない）。切り替えが切の島・経済のない島は None。"""
    config = ctx.config
    if not stocks.enabled(config) or not island.has_economy:
        return None
    plan = Plan(stocks.exchange_open(island, ctx.defs, config, ctx.turn))
    if not plan.open:
        return plan
    width = to_basis(config.get("stocks.band"))
    raw = co.net_worths(island, floor=False)
    for number in stocks.listed(island):
        rec = co.record(island, number)
        assert rec is not None
        if stocks.delist_reason(island, config, number, raw.get(number, 0)) is not None:
            continue  # この月に上場をやめる企業は、売り買いの前に外す（SM-08）
        plan.books[number] = Book(number, max(1, rec.get(stocks.PRICE, 1)), width)
    worths = co.net_worths(island)
    for number in pick_listings(island, ctx):
        plan.books[number] = listing_book(island, ctx, number, worths.get(number, 0))
    for source in SOURCES:
        source(island, ctx, plan.books)
    return plan


def clear_book(book: Book) -> Outcome:
    """1 つの銘柄を板寄せにかける（SM-09）。"""
    buys = [auction.Order(q.quantity, q.limit, q.priority) for q in book.buys if q.quantity > 0]
    sells = [auction.Order(q.quantity, q.limit, q.priority) for q in book.sells if q.quantity > 0]
    buyers = [q.holder for q in book.buys if q.quantity > 0]
    sellers = [q.holder for q in book.sells if q.quantity > 0]
    result = auction.clear(buys, sells, book.reference, width=book.width)
    fills = [
        (buyers[b], sellers[s], quantity)
        for b, s, quantity in auction.match(result.bought, result.sold)
    ]
    return Outcome(result.price, result.volume, result.demand, result.supply, fills)


class Stocks(WorldStage):
    name = "stocks"

    def collect(self, island: IslandState, ctx: StageContext) -> Plan | None:
        return make_plan(island, ctx)

    def resolve(self, requests: dict[int, Any], ctx: StageContext) -> dict[int, Any]:
        results: dict[int, Any] = {}
        for island_id in sorted(requests):
            plan = requests[island_id]
            if plan is None:
                continue
            outcomes = {n: clear_book(plan.books[n]) for n in sorted(plan.books)}
            results[island_id] = (plan, outcomes)
        return results

    def apply(self, island: IslandState, result: Any, ctx: StageContext) -> None:
        if result is None:
            return
        plan, outcomes = result
        config = ctx.config
        venue = stocks.exchange(island, config)
        _delist(island, ctx)  # 売り買いの前に（やめる企業の板は作っていない）
        value = volume = fees = 0
        if plan.open and venue is not None:
            for number in sorted(plan.books):
                book, outcome = plan.books[number], outcomes[number]
                rec = co.record(island, number)
                if rec is None or rec[co.OWNER] != OWNER_PRIVATE:
                    continue
                if book.listing:
                    fees += _list(island, ctx, venue, number, book)
                elif not shares.is_listed(rec):
                    continue
                traded, paid = _settle(island, ctx, venue, number, outcome)
                # 値段: 受け渡しがあればその値段。板寄せでかみ合わなかった月は気配（SM-09）。
                # 板寄せではかみ合ったのに 1 株も受け渡せなかった月は、成り立たなかった値段を
                # 残さず前のまま
                if traded > 0 or outcome.volume <= 0:
                    rec[stocks.PRICE] = outcome.price
                volume += traded
                value += traded * outcome.price
                fees += paid
        if venue is not None:
            # 取引所が動かなかった月も、収入 0 の月として数える（職員の数は直近の収入に合わせる）
            stocks.record_fees(venue, fees)
        stats = island.stats
        stats["stocks.open"] = 1 if plan.open else 0
        stats["stocks.listed"] = len(stocks.listed(island))
        stats["stocks.market_cap"] = stocks.total_cap(island)
        stats["stocks.volume"] = volume
        stats["stocks.turnover"] = value
        stats["stocks.fees"] = fees


def _list(island: IslandState, ctx: StageContext, venue: Facility, number: int, book: Book) -> int:
    """企業を上場させる（SM-07）。上場の料金（払えた額）を返す。"""
    config = ctx.config
    rec = co.record(island, number)
    assert rec is not None
    shares.split_shares(rec, book.times)
    rec[shares.LISTED] = ctx.turn
    rec[stocks.PRICE] = book.reference
    rec.pop(stocks.WANTS, None)
    rec.pop(stocks.INSOLVENT, None)
    fee = stocks.listing_fee(config, book.reference * shares.issued(rec))
    paid = stocks.charge(island, config, venue, co.entity(number), fee)
    island.log.append(
        LogEntry(
            "stock_listed",
            {"firm": co.display_name(island, ctx.defs, number), "price": book.reference},
        )
    )
    return paid


def _affordable(island: IslandState, config: Any, buyer: str, price: int, quantity: int) -> int:
    """buyer が代金と手数料を払える株数（quantity まで）。"""
    have = funds.available(island, Payer(buyer))
    rate = to_basis(config.get("stocks.fee"))
    # 手数料は切り捨てなので、割り算の見積もり（必ず払える数）から 1 株ずつ足して確かめる
    count = min(quantity, have * BASIS // max(1, price * (BASIS + rate)))
    while count < quantity:
        cost = (count + 1) * price
        if cost + stocks.trade_fee(config, cost) > have:
            break
        count += 1
    return max(0, count)


def _settle(
    island: IslandState, ctx: StageContext, venue: Facility, number: int, outcome: Outcome
) -> tuple[int, int]:
    """約定した売り買いの株・代金・手数料を動かす（SM-10）。(動いた株数, 手数料) を返す。"""
    config = ctx.config
    rec = co.record(island, number)
    assert rec is not None
    volume = fees = 0
    for buyer, seller, quantity in outcome.fills:
        # 動かす前に全部確かめる（途中で止まって、代金だけ・株だけが動いた状態を残さない）
        if buyer == seller:
            continue
        if not (stocks.can_trade(number, buyer) and stocks.can_trade(number, seller)):
            continue
        quantity = min(quantity, shares.held(rec, seller))
        quantity = _affordable(island, config, buyer, outcome.price, quantity)
        if quantity <= 0:
            continue
        amount = quantity * outcome.price
        fee = stocks.trade_fee(config, amount)
        shares.transfer(island, number, seller, buyer, quantity, "equity_transfer")
        funds.pay(island, Payer(buyer), seller, amount, stocks.TRADE_JOURNAL)
        fees += stocks.charge(island, config, venue, buyer, fee)
        fees += stocks.charge(island, config, venue, seller, fee)
        volume += quantity
    return volume, fees


def _delist(island: IslandState, ctx: StageContext) -> None:
    """上場をやめる決まり（SM-08）: 建った施設がなくなった企業と、債務超過が
    stocks.delist_turns 続いた企業。株と株主は残る。"""
    numbers = stocks.listed(island)
    if not numbers:
        return
    worths = co.net_worths(island, floor=False)
    for number in numbers:
        rec = co.record(island, number)
        assert rec is not None
        worth = worths.get(number, 0)
        reason = stocks.delist_reason(island, ctx.config, number, worth)
        if worth < 0:
            rec[stocks.INSOLVENT] = rec.get(stocks.INSOLVENT, 0) + 1
        else:
            rec.pop(stocks.INSOLVENT, None)
        if reason is None:
            continue
        stocks.delist(rec)
        name = co.display_name(island, ctx.defs, number)
        island.log.append(LogEntry("stock_delisted", {"firm": name, "reason": reason}))


def exchange_entry(island: IslandState, ctx: StageContext) -> Facility | None:
    """民間の証券取引所の参入（参入の段が呼ぶ。SM-04）: 条件がそろえば資本家階級の出資で開く。"""
    defs, config = ctx.defs, ctx.config
    if stocks.entry_block(island, defs, config, ctx.turn) is not None:
        return None
    pos = stocks.exchange_spot(island, defs, config)
    assert pos is not None
    return stocks.open_exchange(island, defs, config, pos, OWNER_PRIVATE)


def register(registry: Registry) -> None:
    registry.add_stage(Stocks())
